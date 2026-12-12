<#
.SYNOPSIS
  Build a signed release and publish it to the tracker server, so the app on the phone offers the update.

.EXAMPLE
  .\scripts\publish.ps1 -VersionName 1.2 -Notes "Fixes the retry delay"

Needs the release signing key (see README) and SSH access to the server. It raises versionCode by one,
runs the unit tests, builds and verifies the signed APK, uploads it and then switches latest.json so the
phones only see a release whose file is already in place. It does not commit: commit the version bump.
#>
param(
    [Parameter(Mandatory)][string]$VersionName,
    [Parameter(Mandatory)][string]$Notes,
    [string]$Server = $env:EXPENSE_SERVER,   # user@host for scp, for example thyme@100.64.0.1
    [string]$RemoteDir = 'expense-data/app-releases',
    [string]$ToolsDir = (Join-Path $env:USERPROFILE 'android-dev'),
    [string]$SigningProps = (Join-Path $env:USERPROFILE 'android-dev\keys\signing.properties'),
    [switch]$NoUpload
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$gradleFile = Join-Path $repo 'app\build.gradle.kts'

if ($VersionName -notmatch '^[0-9]+(\.[0-9]+){1,2}$') { throw "VersionName must look like 1.2 or 1.2.3" }
if (-not (Test-Path $SigningProps)) { throw "Signing properties not found: $SigningProps" }
if (-not $NoUpload -and -not $Server) { throw 'Give -Server user@host or set EXPENSE_SERVER.' }
$gradleProps = Join-Path $env:USERPROFILE '.gradle\gradle.properties'
if (-not ((Test-Path $gradleProps) -and (Select-String -Path $gradleProps -Pattern '^serverUrl=' -Quiet))) {
    throw "Put serverUrl=https://... (the tracker's address) in $gradleProps so the release talks to your server."
}

$env:JAVA_HOME = Join-Path $ToolsDir 'jdk17'
$env:ANDROID_HOME = Join-Path $ToolsDir 'sdk'
$env:EXPENSE_NOTIFIER_SIGNING = $SigningProps

# 1. Raise the version.
$text = Get-Content $gradleFile -Raw
if ($text -notmatch 'versionCode = (\d+)') { throw 'versionCode not found in app/build.gradle.kts' }
$oldCode = [int]$Matches[1]
$newCode = $oldCode + 1
$text = $text -replace 'versionCode = \d+', "versionCode = $newCode" -replace 'versionName = "[^"]*"', "versionName = `"$VersionName`""
$utf8 = New-Object System.Text.UTF8Encoding($false)   # no byte-order mark (Windows PowerShell adds one with -Encoding utf8)
[IO.File]::WriteAllText($gradleFile, $text, $utf8)
Write-Host "Version $oldCode -> $newCode ($VersionName)"

# 2. Test and build.
Push-Location $repo
try {
    # Gradle writes harmless warnings to stderr (for example about the Kotlin daemon); only its exit code matters.
    $ErrorActionPreference = 'Continue'
    & .\gradlew.bat testDebugUnitTest assembleRelease --no-daemon --console=plain 2>&1 | Out-Host
    $gradleExit = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($gradleExit -ne 0) { throw 'Gradle failed; the version bump in app/build.gradle.kts is still in place.' }
} finally { Pop-Location }

$apk = Join-Path $repo 'app\build\outputs\apk\release\app-release.apk'
if (-not (Test-Path $apk)) { throw 'The release APK was not produced (is the signing key configured?).' }

# 3. Check that it is really signed.
$apksigner = Get-ChildItem (Join-Path $env:ANDROID_HOME 'build-tools') -Recurse -Filter apksigner.bat | Sort-Object FullName | Select-Object -Last 1
& $apksigner.FullName verify --print-certs $apk | Select-String 'certificate SHA-256 digest'
if ($LASTEXITCODE -ne 0) { throw 'apksigner could not verify the APK.' }

# 4. Stage the two files.
$stage = Join-Path $env:TEMP "expense-notifier-release-$newCode"
Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory $stage | Out-Null
$apkName = "expense-notifier-$newCode.apk"
Copy-Item $apk (Join-Path $stage $apkName)
$latest = @{ version_code = $newCode; version_name = $VersionName; file = $apkName; notes = $Notes } | ConvertTo-Json
[IO.File]::WriteAllText((Join-Path $stage 'latest.json'), $latest, $utf8)
$size = [math]::Round((Get-Item (Join-Path $stage $apkName)).Length / 1KB)
Write-Host "Built $apkName ($size KB). Staged in $stage"

if ($NoUpload) { Write-Host 'Not uploading (-NoUpload).'; return }

# 5. Upload: the APK first, then switch latest.json in one step.
ssh $Server "mkdir -p $RemoteDir"
scp (Join-Path $stage $apkName) "${Server}:$RemoteDir/$apkName"
if ($LASTEXITCODE -ne 0) { throw 'Uploading the APK failed.' }
scp (Join-Path $stage 'latest.json') "${Server}:$RemoteDir/latest.json.new"
if ($LASTEXITCODE -ne 0) { throw 'Uploading latest.json failed.' }
ssh $Server "mv $RemoteDir/latest.json.new $RemoteDir/latest.json && ls -l $RemoteDir"
Write-Host "Published $VersionName ($newCode). Phones see it at their next check, or when the app is opened."
Write-Host 'Remember to commit the version bump in app/build.gradle.kts.'
