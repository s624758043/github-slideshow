"""Pure prediction domain — must not import adapters or DB."""

from app.domain.poisson import ScoreMatrix, build_dixon_coles_matrix
from app.domain.settlement import settle_handicap_three_way, settle_handicap_quarter
from app.domain.strength import VenueIndex, build_prekick_index, build_venue_index, expected_goals

__all__ = [
    "ScoreMatrix",
    "VenueIndex",
    "build_dixon_coles_matrix",
    "build_prekick_index",
    "build_venue_index",
    "expected_goals",
    "settle_handicap_quarter",
    "settle_handicap_three_way",
]

# Guard: adapters must never be imported from domain package root.
assert "app.adapters" not in __name__
