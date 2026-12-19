[CmdletBinding()]
param([switch]$Offline, [switch]$Lint, [switch]$Clean)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$mapped = $null
$saved = @{}
foreach ($name in 'JAVA_HOME','ANDROID_HOME','ANDROID_USER_HOME','GRADLE_USER_HOME','GRADLE_OPTS','Path') {
    $saved[$name] = [Environment]::GetEnvironmentVariable($name,'Process')
}
Push-Location
try {
    if ($root -match '[^\x00-\x7F]') {
        $drive = 'R','S','T','U','V','W','X','Y','Z' | Where-Object {
            -not (Get-PSDrive -Name $_ -ErrorAction SilentlyContinue)
        } | Select-Object -First 1
        if (!$drive) { throw 'No free drive for ASCII build path.' }
        subst.exe "${drive}:" $root
        if ($LASTEXITCODE) { throw 'Could not map a temporary drive.' }
        $mapped = "${drive}:"
        $root = "$mapped\"
    }
    Set-Location -LiteralPath (Join-Path $root 'android')
    $out = Join-Path $root 'builds\android'
    New-Item -ItemType Directory -Force -Path $out | Out-Null
    $tc = Join-Path $out 'toolchain'
    $gradle = '.\gradlew.bat'
    if (Test-Path "$tc\sdk\platforms\android-35\android.jar") {
        $env:ANDROID_HOME = "$tc\sdk"
        $env:ANDROID_USER_HOME = "$tc\android-user"
        $env:GRADLE_USER_HOME = "$tc\gradle-user"
        $env:JAVA_HOME = (Get-Item "$tc\jdk\jdk-17*" | Select-Object -First 1).FullName
        if (Test-Path "$tc\gradle\gradle-8.9\bin\gradle.bat") {
            $gradle = "$tc\gradle\gradle-8.9\bin\gradle.bat"
        }
    }
    if (!$env:ANDROID_HOME) { $env:ANDROID_HOME = $env:ANDROID_SDK_ROOT }
    if (!$env:ANDROID_HOME) { throw 'Set ANDROID_HOME to the Android SDK.' }
    if ($env:JAVA_HOME) { $env:Path = "$env:JAVA_HOME\bin;$env:Path" }
    if (!$Offline -and $env:HTTPS_PROXY -and !$env:GRADLE_OPTS) {
        $proxy = [uri]$env:HTTPS_PROXY
        if ($proxy.Host -and $proxy.Port -gt 0) {
            $env:GRADLE_OPTS = "-Dhttps.proxyHost=$($proxy.Host) -Dhttps.proxyPort=$($proxy.Port)"
        }
    }
    $bt = Join-Path $env:ANDROID_HOME 'build-tools\34.0.0'
    $tasks = @('testDebugUnitTest','assembleDebug','--no-daemon')
    if ($Clean) { $tasks = @("clean") + $tasks }
    if ($Offline) { $tasks += '--offline' }
    if ($Lint) { $tasks += 'lintDebug' }
    & $gradle @tasks
    if ($LASTEXITCODE) { throw 'Gradle failed.' }
    $apk = 'app\build\outputs\apk\debug\app-debug.apk'
    & "$bt\apksigner.bat" verify --verbose --print-certs $apk
    if ($LASTEXITCODE) { throw 'APK signature verification failed.' }
    & "$bt\zipalign.exe" -c 4 $apk
    if ($LASTEXITCODE) { throw 'APK alignment check failed.' }
    $info = & "$bt\aapt.exe" dump badging $apk
    if ($LASTEXITCODE -or !($info -match "launchable-activity: name='lan.rgs.MainActivity'") -or
        !($info -match "versionCode='15' versionName='3.5.1-debug'") -or
        ($info -match "^native-code:")) { throw 'Unexpected APK metadata.' }
    Copy-Item -LiteralPath $apk -Destination "$out\LiveScan.apk" -Force
    $hash = (Get-FileHash "$out\LiveScan.apk" -Algorithm SHA256).Hash
    "$hash  LiveScan.apk" | Set-Content -Encoding ASCII -LiteralPath "$out\LiveScan.apk.sha256"
    Write-Output "builds/android/LiveScan.apk  SHA256 $hash"
} finally {
    Pop-Location
    if ($mapped) { subst.exe $mapped /D }
    foreach ($name in $saved.Keys) {
        [Environment]::SetEnvironmentVariable($name,$saved[$name],'Process')
    }
}
