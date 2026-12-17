# Read-only native validation. This script never registers or runs a task.
[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory = $true)]
    [string] $PreviewDirectory
)

$ErrorActionPreference = 'Stop'
$roles = @('fixtures', 'predict', 'results', 'quality', 'evaluate', 'sync')
$directory = (Resolve-Path -LiteralPath $PreviewDirectory).Path
$service = $null
if (-not $WhatIfPreference) {
    $service = New-Object -ComObject 'Schedule.Service'
    $service.Connect()
}
foreach ($role in $roles) {
    $name = "Football-RC050-Phase2-$role.xml"
    $file = Join-Path $directory $name
    $text = [System.IO.File]::ReadAllText($file)
    [xml] $preview = $text
    $ns = New-Object System.Xml.XmlNamespaceManager($preview.NameTable)
    $ns.AddNamespace('t', 'http://schemas.microsoft.com/windows/2004/02/mit/task')
    $enabled = $preview.SelectSingleNode('/t:Task/t:Settings/t:Enabled', $ns)
    if ($null -eq $enabled -or $enabled.InnerText -ne 'false') {
        throw "Task preview is not explicitly disabled: $name"
    }
    if ($PSCmdlet.ShouldProcess($name, 'Validate Task Scheduler definition in memory')) {
        $definition = $service.NewTask(0)
        $definition.XmlText = $text
        if ($definition.Settings.Enabled) {
            throw "Task Scheduler native parser returned an enabled task: $name"
        }
        Write-Output "Validated in memory (not registered): $name"
    }
}
