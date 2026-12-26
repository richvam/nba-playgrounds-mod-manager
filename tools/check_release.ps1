# Tries what tools/build_release.py made: unzips the portable copy, installs,
# starts both, updates over the install, and uninstalls. For the build machine;
# it installs into a folder under $env:RUNNER_TEMP.
$ErrorActionPreference = "Stop"
$name = "NBA Playgrounds Mod Manager"
$temp = Join-Path $env:RUNNER_TEMP "release-check"
$zip = Get-Item "dist/*-portable.zip"
$setup = Get-Item "dist/*-setup.exe"

function Test-Folder($folder) {
    $top = (Get-ChildItem $folder | Sort-Object Name).Name -join ", "
    if ($top -ne "app, LICENSE.txt, $name.exe, README.txt") { throw "unexpected layout: $top" }
    foreach ($f in "plugins/XAPOFX1_5.dll", "assets/fonts/ChakraPetch-BoldItalic.ttf") {
        if (-not (Test-Path "$folder/app/$f")) { throw "$f is missing" }
    }
    # A crash at startup shows a window too, with another title.
    $app = Start-Process "$folder/$name.exe" -PassThru
    $title = ""
    foreach ($i in 1..40) {
        Start-Sleep -Milliseconds 500
        $app.Refresh()
        if ($app.HasExited) { throw "the app closed by itself ($($app.ExitCode))" }
        $title = $app.MainWindowTitle
        if ($title) { break }
    }
    Start-Sleep 5
    $app.Refresh()
    if ($app.HasExited) { throw "the app closed by itself ($($app.ExitCode))" }
    if (-not $title.StartsWith($name)) { throw "unexpected window: '$title'" }
    Stop-Process -Id $app.Id -Force
    $app.WaitForExit()
    Write-Host "ok: $folder ($title)"
}

function Invoke-Quiet($exe, $options) {
    $p = Start-Process $exe $options -PassThru -Wait
    if ($p.ExitCode) { throw "$exe ended with $($p.ExitCode)" }
}

Expand-Archive $zip "$temp/portable"
if (@(Get-ChildItem "$temp/portable").Count -ne 1) { throw "the zip has loose files" }
Test-Folder "$temp/portable/$name"

$dir = "$temp/installed"
$quiet = "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CURRENTUSER"
Invoke-Quiet $setup "$quiet /DIR=`"$dir`""
Test-Folder $dir
$link = Join-Path ([Environment]::GetFolderPath("Programs")) "$name.lnk"
if (-not (Test-Path $link)) { throw "no Start menu entry" }
Invoke-Quiet $setup $quiet                      # an update goes where the last one went
Test-Folder $dir
Invoke-Quiet "$dir/app/uninstall/unins000.exe" "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART"
foreach ($i in 1..20) { if (-not (Test-Path $dir)) { break }; Start-Sleep 1 }
if ((Test-Path $dir) -or (Test-Path $link)) { throw "the uninstaller left something behind" }
Write-Host "ok: installed, updated and uninstalled"
