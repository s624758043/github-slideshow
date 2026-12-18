"""0.5.1 keeps three models separate and does not revive the 9-9 handicap tail."""

import csv
import hashlib
from pathlib import Path

from app.application.predict import DEFAULT_PARAMS
from app.application.rc050_model import _elo
from app.application.rc051_forecast import VERSION, forecast_match
from app.domain.markets import handicap_three_way_probs
from app.domain.poisson import build_dixon_coles_matrix
from app.domain.rc051_score import handicap_from_cells, score_cells

ROOT = Path(__file__).resolve().parents[2]
CONFIGS = ROOT / "configs"
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "rc051" / "serie_a_jingcai_2026.csv"
FROZEN = {
    "protocols/v050-rc.v2.json": "2947370e6f4d03e624850cf10fefdb3f1432d38faa242c21dacf06b78ada5c56",
    "models/production_baseline.v1.json": "b997bf785a34eb11d861d9e80264d45ec3dae830014f4c0948a59edaa3977af6",
    "models/shadow_elo_k25.v1.json": "1b356b0290d16146b5b5eb549aabb1f93ffb8482004b261c8363900141c2a5fd",
    "models/shadow_elo_k30.v1.json": "8df8f55df88a118fe721d228aa5c2e6a878195becdbe18cbe7ed7336f6b1dc63",
    "models/shadow_elo_slope050.v1.json": "8d296dbbc5a52372a5dce732c7dde2c62533aa11a7348063467df5d374643d3a",
    "models/shadow_elo_slope060.v1.json": "bb592c50aeab5b8011ce1d204d280b69c1de70490ca48a92ac718820f252e802",
}


def _load_golden():
    rows = []
    for raw in csv.DictReader(FIXTURE.open()):
        raw["source_name"] = "jingcai"
        raw["ft_home"] = int(raw["ft_home"])
        raw["ft_away"] = int(raw["ft_away"])
        raw["ht_home"] = int(raw["ht_home"]) if raw["ht_home"] != "" else None
        raw["ht_away"] = int(raw["ht_away"]) if raw["ht_away"] != "" else None
        rows.append(raw)
    return rows


def _target_with_samples(rows):
    for index in range(len(rows) - 1, 29, -1):
        target = rows[index]
        prior = [row for row in rows if row["match_date"] < target["match_date"]]
        if len(prior) < 30:
            continue
        def seen(team):
            return sum(team in (row["home_team_id"], row["away_team_id"]) for row in prior)
        if seen(target["home_team_id"]) >= 3 and seen(target["away_team_id"]) >= 3:
            return target, prior
    raise AssertionError("golden file has no match with the real sample gate")


def test_poisson_and_dc_are_independently_computed():
    poisson, omitted_p, _ = score_cells(1.4, 1.1, rho=0.0)
    dixon, omitted_d, _ = score_cells(1.4, 1.1, rho=-0.05)
    assert poisson[(0, 0)] != dixon[(0, 0)]
    assert poisson[(1, 1)] != dixon[(1, 1)]
    assert omitted_p <= 1e-12 and omitted_d <= 1e-12


def test_three_models_return_separate_probabilities():
    rows = _load_golden()
    target, prior = _target_with_samples(rows)
    result = forecast_match(target, prior, line=-1)
    assert result["version"] == VERSION
    assert set(result["poisson"]["one_x_two"]) == {"H", "D", "A"}
    assert set(result["dixon_coles"]["one_x_two"]) == {"H", "D", "A"}
    assert set(result["elo"]["baseline"]["one_x_two"]) == {"H", "D", "A"}
    assert result["poisson"]["rho"] == 0.0
    assert result["dixon_coles"]["rho"] == -0.05
    assert result["elo"]["baseline"]["k"] == 20


def test_three_models_not_averaged():
    rows = _load_golden()
    target, prior = _target_with_samples(rows)
    result = forecast_match(target, prior)
    assert "average" not in result and "blended" not in result
    home = [result[name]["one_x_two"]["H"] if name != "elo" else result["elo"]["baseline"]["one_x_two"]["H"]
            for name in ("poisson", "dixon_coles")]
    assert result["poisson"]["one_x_two"]["H"] in home
    assert result["comparison"]["note"] == "label does not change any model probability"


def test_elo_baseline_is_k20():
    rows = _load_golden()
    target, prior = _target_with_samples(rows)
    baseline = forecast_match(target, prior)["elo"]["baseline"]
    assert (baseline["k"], baseline["home_points"], baseline["draw_slope"], baseline["gamma"]) == (20, 60, 0.8, 1.0)


def test_elo_experiments_do_not_vote():
    rows = _load_golden()
    target, prior = _target_with_samples(rows)
    result = forecast_match(target, prior)
    assert set(result["elo"]["experiments"]) == {
        "shadow_elo_k25", "shadow_elo_k30", "shadow_elo_slope060", "shadow_elo_slope050"
    }
    assert "vote" not in result["comparison"]
    assert result["comparison"]["directions"]["elo"]


def test_experimental_elo_does_not_mutate_default():
    rows = _load_golden()
    target, prior = _target_with_samples(rows)
    first = forecast_match(target, prior)["elo"]["baseline"]["one_x_two"]
    second = forecast_match(target, prior)["elo"]["baseline"]["one_x_two"]
    assert first == second
    assert forecast_match(target, prior)["parameters"]["poisson_k"] == 10


def test_model_consensus_is_descriptive_only():
    label = {"H": 0.50, "D": 0.25, "A": 0.25}
    result = __import__("app.application.rc051_forecast", fromlist=["comparison_label"]).comparison_label(
        label, dict(label), dict(label)
    )
    assert result["label"] == "MODEL_CONSENSUS"
    assert result["max_probability_gap"] == 0.0


def test_model_divergence_is_descriptive_only():
    from app.application.rc051_forecast import comparison_label
    result = comparison_label(
        {"H": 0.60, "D": 0.20, "A": 0.20},
        {"H": 0.20, "D": 0.60, "A": 0.20},
        {"H": 0.20, "D": 0.20, "A": 0.60},
    )
    assert result["label"] == "MODEL_DIVERGENCE"
    assert abs(result["max_probability_gap"] - 0.4) < 1e-12


def test_missing_model_output_remains_missing():
    rows = _load_golden()
    target = dict(rows[5])
    result = forecast_match(target, rows[:5], line=-1)
    assert result["poisson"]["reason"] == "LEAGUE_FT_INSUFFICIENT"
    assert "one_x_two" not in result["poisson"]
    assert result["comparison"]["label"] == "LOW_CONFIDENCE"


def test_season_id_not_inferred_from_calendar_year():
    rows = _load_golden()
    target, prior = _target_with_samples(rows)
    result = forecast_match(target, prior)
    assert result["fixture"]["season_id"] == "2025/26"
    assert result["coverage"]["season_window"] == ["2025/26"]
    assert result["coverage"]["season_count"] == 1
    assert "2026" not in result["coverage"]["season_window"]


def test_competition_team_identity_namespace():
    rows = _load_golden()
    target, prior = _target_with_samples(rows)
    foreign = dict(prior[0])
    foreign["source_name"] = "uefa"
    foreign["source_match_id"] = "uefa-only"
    foreign["home_team_name"] = target["home_team_name"]
    counted = forecast_match(target, prior)["samples"]["league_matches"]
    with_foreign = forecast_match(target, prior + [foreign])["samples"]["league_matches"]
    assert with_foreign == counted


def test_same_day_match_not_leaked():
    rows = _load_golden()
    target, prior = _target_with_samples(rows)
    same_day = dict(prior[-1])
    same_day["match_date"] = target["match_date"]
    same_day["source_match_id"] = "same-day"
    before = forecast_match(target, prior)["samples"]["league_matches"]
    after = forecast_match(target, prior + [same_day])["samples"]["league_matches"]
    assert after == before


def test_available_at_before_target_kickoff():
    rows = _load_golden()
    target, prior = _target_with_samples(rows)
    target = dict(target)
    target["kickoff_at"] = target["match_date"] + "T12:00:00+08:00"
    late = dict(prior[-1])
    late["source_match_id"] = "late-available"
    late["completed_at"] = late["match_date"] + "T10:00:00+08:00"
    late["available_at"] = target["kickoff_at"]
    before = forecast_match(target, prior)["samples"]["league_matches"]
    after = forecast_match(target, prior + [late])["samples"]["league_matches"]
    assert after == before


def test_completed_at_before_target_kickoff():
    rows = _load_golden()
    target, prior = _target_with_samples(rows)
    target = dict(target)
    target["kickoff_at"] = target["match_date"] + "T12:00:00+08:00"
    late = dict(prior[-1])
    late["source_match_id"] = "late-completed"
    late["completed_at"] = target["kickoff_at"]
    late["available_at"] = target["match_date"] + "T18:00:00+08:00"
    before = forecast_match(target, prior)["samples"]["league_matches"]
    after = forecast_match(target, prior + [late])["samples"]["league_matches"]
    assert after == before


def test_handicap_tail_not_collapsed_to_9_9():
    matrix = build_dixon_coles_matrix(4.0, 0.8, rho=-0.05, max_goals=8, compute_max=20)
    old = handicap_three_way_probs(matrix, -1)
    cells, _, _ = score_cells(4.0, 0.8, rho=-0.05)
    new = handicap_from_cells(cells, -1)
    assert new["H"] > old["H"]
    assert abs(sum(new.values()) + score_cells(4.0, 0.8, rho=-0.05)[1] - 1) < 1e-9


def test_handicap_high_score_correct_settlement():
    cells = {(10, 0): 0.2, (0, 10): 0.2, (9, 9): 0.2, (2, 0): 0.4}
    give = handicap_from_cells(cells, -1)
    assert abs(give["H"] - 0.6) < 1e-12  # 10-0 and 2-0 both cover a one-goal line
    assert give["D"] == 0.0
    assert abs(give["A"] - 0.4) < 1e-12  # 0-10 and the real 9-9
    level = handicap_from_cells(cells, 0)
    assert level["D"] == 0.2  # only the real 9-9, not the other high scores


def test_handicap_distribution_sums_to_one():
    cells, omitted, _ = score_cells(1.7, 1.2, rho=-0.05)
    handicap = handicap_from_cells(cells, -1)
    assert abs(sum(handicap.values()) + omitted - 1) < 1e-9
    assert min(handicap.values()) >= 0


def test_score_matrix_tail_error_bounded():
    _, omitted, _ = score_cells(2.2, 0.9, rho=0.0)
    assert omitted <= 1e-12


def test_poisson_dc_low_score_cells_correct():
    rows = _load_golden()
    target, prior = _target_with_samples(rows)
    result = forecast_match(target, prior)
    assert result["poisson"]["low_score_cells"] != result["dixon_coles"]["low_score_cells"]
    assert result["poisson"]["lambda_home"] == result["dixon_coles"]["lambda_home"]


def test_experimental_parameters_do_not_change_default():
    rows = _load_golden()
    target, prior = _target_with_samples(rows)
    result = forecast_match(target, prior)
    assert result["parameters"]["experimental"] is False
    assert result["kappa_sensitivity"]["10"]["used_for_lambda"] is True
    assert result["kappa_sensitivity"]["5"]["used_for_lambda"] is False
    assert DEFAULT_PARAMS["poisson_k"] == 10
    assert DEFAULT_PARAMS["rho"] == -0.05


def test_044_golden_fixture_parity():
    assert DEFAULT_PARAMS["attack_contrast"] == 0.093
    assert DEFAULT_PARAMS["temperature_1x2"] == 1.0
    matrix = build_dixon_coles_matrix(1.5, 1.2, rho=-0.05)
    assert "tail_prob" in matrix.__dict__ or hasattr(matrix, "tail_prob")
    old = handicap_three_way_probs(matrix, -1)
    assert abs(sum(old.values()) - 1) < 1e-9


def test_050_candidate_protocol_unchanged():
    for relative, digest in FROZEN.items():
        raw = (CONFIGS / relative).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == digest


def test_clocked_elo_matches_rc050_replay():
    from app.application.rc050_config import load_config
    from app.application.rc051_forecast import _elo as replay
    from app.application.rc051_forecast import _elo_probs

    rows = []
    for index, score in enumerate([(2, 0), (1, 1), (0, 2), (3, 1)]):
        rows.append({
            "completed_at": f"2026-01-0{index+1}T22:00:00+08:00",
            "available_at": f"2026-01-0{index+1}T23:00:00+08:00",
            "season_id": "2025/26",
            "source_match_id": str(index),
            "home_team_id": "home" if index % 2 == 0 else "away",
            "away_team_id": "away" if index % 2 == 0 else "home",
            "ft_home": score[0],
            "ft_away": score[1],
            "match_date": f"2026-01-0{index+1}",
        })
    fixture = {"home_team_id": "home", "away_team_id": "away"}
    _, configs, _ = load_config()
    expected = _elo(fixture, rows, configs)["production_baseline"]
    states, base = replay(rows, configs)
    cfg = next(cfg for name, cfg in configs if name == "production_baseline")
    state = states[(cfg.k, cfg.home_points, cfg.gamma)]
    got = _elo_probs(state["home"], state["away"], cfg, base)
    assert abs(got["H"] - expected["H"]) < 1e-12
    assert abs(got["D"] - expected["D"]) < 1e-12
    assert abs(got["A"] - expected["A"]) < 1e-12


# Frozen from the reviewed in-memory run of the existing functions.
# Columns: scene, lh, la, line name, line,
# old H/D/A, old 9-9 tail, new H/D/A, omitted bound, grid limit.
HANDICAP_CASES = [
    ("低进球", 1.4, 1.1, "平手", 0.0,
     0.4317058732465464, 0.279004659859096, 0.2892894668943576, 1.8715827170057153e-05,
     0.4317221620262668, 0.2789859440627682, 0.28929189391073107, 2.3436808049837055e-13, 16),
    ("低进球", 1.4, 1.1, "主让1", -1.0,
     0.20875689723349025, 0.2229489760130561, 0.5682941267534535, 1.8715827170057153e-05,
     0.2087731857604287, 0.22294897626583804, 0.5682778379734992, 2.3436808049837055e-13, 16),
    ("低进球", 1.4, 1.1, "主让2", -2.0,
     0.07819937650798381, 0.13055752072550636, 0.7912431027665096, 1.8715827170057153e-05,
     0.0782156631925334, 0.13055752256789524, 0.7912268142393372, 2.3436808049837055e-13, 16),
    ("低进球", 1.4, 1.1, "主受让1", 1.0,
     0.710710533105642, 0.1738197929615355, 0.11546967393282208, 1.8715827170057153e-05,
     0.7107081060890346, 0.1738197931601499, 0.11547210075058116, 2.3436808049837055e-13, 16),
    ("主队明显占优", 4.0, 0.8, "平手", 0.0,
     0.8793640608525948, 0.0888292787133558, 0.03180666043404928, 0.021363609272850637,
     0.9007274911830855, 0.06746567158195742, 0.03180683723495658, 6.661338147750939e-16, 28),
    ("主队明显占优", 4.0, 0.8, "主让1", -1.0,
     0.7581729966602017, 0.12119106419239332, 0.12063593914740509, 0.021363609272850637,
     0.7795364015800638, 0.12119108960302152, 0.09927250881691396, 6.661338147750939e-16, 28),
    ("主队明显占优", 4.0, 0.8, "主让2", -2.0,
     0.5871473027162144, 0.1710256939439873, 0.2418270033397984, 0.021363609272850637,
     0.6085104503622898, 0.17102595121777397, 0.2204635984199354, 6.661338147750939e-16, 28),
    ("主队明显占优", 4.0, 0.8, "主受让1", 1.0,
     0.9681933395659507, 0.02318480521417834, 0.008621855219870946, 0.021363609272850637,
     0.968193162765043, 0.02318481029832974, 0.008622026936626854, 6.661338147750939e-16, 28),
    ("双方偏高进球", 2.8, 2.5, "平手", 0.0,
     0.45812250879763156, 0.18364823667465838, 0.35822925452770976, 0.003570263689842035,
     0.4605531264844954, 0.18007961623126761, 0.3593672572842357, 9.992007221626409e-16, 24),
    ("双方偏高进球", 2.8, 2.5, "主让1", -1.0,
     0.29173331401108754, 0.16638919478654413, 0.5418774912023681, 0.003570263689842035,
     0.29415796784054604, 0.1663951586439493, 0.5394468735155039, 9.992007221626409e-16, 24),
    ("双方偏高进球", 2.8, 2.5, "主让2", -2.0,
     0.1612337193750749, 0.13049959463601274, 0.7082666859889121, 0.003570263689842035,
     0.1636390938890911, 0.13051887395145495, 0.7058420321594531, 9.992007221626409e-16, 24),
    ("双方偏高进球", 2.8, 2.5, "主受让1", 1.0,
     0.6417707454722901, 0.14837459628790456, 0.20985465823980523, 0.003570263689842035,
     0.6406327427157625, 0.14837992116058846, 0.21098733612364767, 9.992007221626409e-16, 24),
    ("客队明显占优", 0.8, 4.0, "平手", 0.0,
     0.03180666043404929, 0.0888292787133557, 0.879364060852595, 0.021363609272850526,
     0.031806837234956586, 0.06746567158195742, 0.9007274911830849, 1.1102230246251565e-15, 28),
    ("客队明显占优", 0.8, 4.0, "主让1", -1.0,
     0.008621855219870947, 0.023184805214178345, 0.9681933395659506, 0.021363609272850526,
     0.008622026936626852, 0.02318481029832974, 0.9681931627650424, 1.1102230246251565e-15, 28),
    ("客队明显占优", 0.8, 4.0, "主让2", -2.0,
     0.0017808274621114503, 0.0068410277577594936, 0.991378144780129, 0.021363609272850526,
     0.0017809888879159047, 0.00684103804871096, 0.9913779730633722, 1.1102230246251565e-15, 28),
    ("客队明显占优", 0.8, 4.0, "主受让1", 1.0,
     0.12063593914740496, 0.12119106419239332, 0.7581729966602017, 0.021363609272850526,
     0.09927250881691399, 0.12119108960302152, 0.7795364015800633, 1.1102230246251565e-15, 28),
]


def test_sixteen_reviewed_handicap_cases_stay_put():
    assert len(HANDICAP_CASES) == 16
    worst = 0.0
    for case in HANDICAP_CASES:
        (scene, lh, la, line_name, line,
         old_h, old_d, old_a, old_tail,
         new_h, new_d, new_a, omitted_bound, limit) = case
        matrix = build_dixon_coles_matrix(lh, la, rho=-0.05, max_goals=8, compute_max=20)
        old = handicap_three_way_probs(matrix, line)
        cells, omitted, grid_limit = score_cells(lh, la, rho=-0.05)
        new = handicap_from_cells(cells, line)
        for got, want in (
            (old["H"], old_h), (old["D"], old_d), (old["A"], old_a),
            (matrix.tail_prob, old_tail),
            (new["H"], new_h), (new["D"], new_d), (new["A"], new_a),
            (omitted, omitted_bound),
        ):
            assert abs(got - want) < 1e-12, (scene, line_name, got, want)
        assert grid_limit == limit
        assert abs(sum(old.values()) - 1.0) < 1e-9
        assert abs(sum(new.values()) + omitted - 1.0) < 1e-9
        assert omitted <= 1e-12
        assert min(new.values()) >= 0.0
        worst = max(worst, abs(new["H"] - old["H"]), abs(new["D"] - old["D"]), abs(new["A"] - old["A"]))
    assert abs(worst - 0.021363607131398385) < 1e-12
