param(
    [switch]$SkipInstall
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$GenerateScript = Join-Path $ProjectRoot "scripts\generate_embedded_config.py"
$GenerateIconScript = Join-Path $ProjectRoot "scripts\generate_app_icon.py"
$EmbeddedConfig = Join-Path $ProjectRoot "app\config\embedded_config.py"
$LogoPng = Join-Path $ProjectRoot "images\logo.png"
$AppIcon = Join-Path $ProjectRoot "images\app.ico"

function Get-EnvVersion {
    param([string]$EnvFilePath)

    $defaultVersion = "v1.0.0"
    foreach ($line in Get-Content -LiteralPath $EnvFilePath) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith("#")) {
            continue
        }
        if ($trimmed -match '^VERSION\s*=\s*(.+)$') {
            $value = $Matches[1].Trim()
            if ($value -match '^[''\"](.+)[''\"]$') {
                $value = $Matches[1]
            }
            if ($value) {
                return $value
            }
        }
    }
    return $defaultVersion
}

function Get-SafeBuildVersion {
    param([string]$Version)

    $sanitized = ($Version -replace '[^\w\.\-]', '')
    if (-not $sanitized) {
        return "v1.0.0"
    }
    return $sanitized
}

function Stop-RunningApp {
    param([string]$ProcessName)

    $processes = @(Get-Process -Name $ProcessName -ErrorAction SilentlyContinue)
    if ($processes.Count -eq 0) {
        return
    }

    Write-Host "Dang dong $ProcessName dang chay ($($processes.Count) tien trinh)..." -ForegroundColor Yellow
    $processes | Stop-Process -Force
    Start-Sleep -Seconds 2
}

function Publish-OneFileBuild {
    param(
        [string]$StagingExe,
        [string]$FinalExe
    )

    if (-not (Test-Path -LiteralPath $StagingExe)) {
        throw "Khong tim thay file build tam: $StagingExe"
    }

    $finalDir = Split-Path -Parent $FinalExe
    New-Item -ItemType Directory -Force -Path $finalDir | Out-Null
    if (Test-Path -LiteralPath $FinalExe) {
        Remove-Item -LiteralPath $FinalExe -Force
    }

    Copy-Item -LiteralPath $StagingExe -Destination $FinalExe -Force
}

if (-not (Test-Path -LiteralPath $Python)) {
    throw "Khong tim thay .venv. Hay chay: python -m venv .venv"
}

$EnvFile = Join-Path $ProjectRoot ".env"
$CredentialsDir = Join-Path $ProjectRoot "credentials"
if (-not (Test-Path -LiteralPath $EnvFile)) {
    throw "Khong tim thay .env. Can file nay tren may build de nhung cau hinh vao EXE."
}
if (-not (Test-Path -LiteralPath $CredentialsDir)) {
    throw "Khong tim thay thu muc credentials."
}
$CredentialFiles = @(Get-ChildItem -LiteralPath $CredentialsDir -Filter "*.json" -File)
if ($CredentialFiles.Count -eq 0) {
    throw "Khong tim thay credentials/*.json."
}
if (-not (Test-Path -LiteralPath $LogoPng)) {
    throw "Khong tim thay images/logo.png de tao icon app."
}

$AppVersion = Get-SafeBuildVersion (Get-EnvVersion -EnvFilePath $EnvFile)
$BuildName = "TayDuKy_$AppVersion"
$OutputExe = Join-Path $ProjectRoot "dist\$BuildName.exe"
$StagingDistRoot = Join-Path $ProjectRoot "dist\_pyinstaller_staging"
$PyInstallerWorkPath = Join-Path $ProjectRoot "build\pyinstaller\work"
$PyInstallerSpecPath = Join-Path $ProjectRoot "build\pyinstaller\spec"
$ImagesDir = Join-Path $ProjectRoot "images"
$MainEntry = Join-Path $ProjectRoot "main.py"

if (-not $SkipInstall) {
    & $Python -m pip install -r (Join-Path $ProjectRoot "requirements-build.txt")
    if ($LASTEXITCODE -ne 0) {
        throw "Cai dependency build that bai."
    }
}

Stop-RunningApp -ProcessName $BuildName

Push-Location $ProjectRoot
try {
    & $Python $GenerateScript
    if ($LASTEXITCODE -ne 0) {
        throw "Tao embedded_config.py that bai."
    }

    & $Python $GenerateIconScript
    if ($LASTEXITCODE -ne 0) {
        throw "Tao app.ico tu images/logo.png that bai."
    }

    if (Test-Path -LiteralPath $StagingDistRoot) {
        Remove-Item -LiteralPath $StagingDistRoot -Recurse -Force
    }
    New-Item -ItemType Directory -Force -Path $PyInstallerWorkPath | Out-Null
    New-Item -ItemType Directory -Force -Path $PyInstallerSpecPath | Out-Null

    & $Python -m PyInstaller `
        --noconfirm `
        --clean `
        --windowed `
        --onefile `
        --noupx `
        --name $BuildName `
        --icon $AppIcon `
        --distpath $StagingDistRoot `
        --workpath $PyInstallerWorkPath `
        --specpath $PyInstallerSpecPath `
        --add-data "$ImagesDir;images" `
        --collect-all MetaTrader5 `
        $MainEntry

    if ($LASTEXITCODE -ne 0) {
        throw "Build $BuildName.exe that bai."
    }

    Publish-OneFileBuild `
        -StagingExe (Join-Path $StagingDistRoot "$BuildName.exe") `
        -FinalExe $OutputExe
}
finally {
    if (Test-Path -LiteralPath $EmbeddedConfig) {
        Remove-Item -LiteralPath $EmbeddedConfig -Force
    }
    if (Test-Path -LiteralPath $StagingDistRoot) {
        Remove-Item -LiteralPath $StagingDistRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
    Pop-Location
}

Write-Host ""
Write-Host "Build thanh cong: $OutputExe" -ForegroundColor Green
Write-Host "Phien ban: $AppVersion (doc tu VERSION trong .env)" -ForegroundColor Yellow
Write-Host "Gia tri .env va Google credentials da duoc nhung vao bytecode trong EXE (khong co file .env/JSON rieng)." -ForegroundColor Yellow
Write-Host "Chi build tren may tin cay; khong commit .env, credentials/*.json hay embedded_config.py." -ForegroundColor Yellow
Write-Host "Chi can gui 1 file $BuildName.exe cho nguoi dung." -ForegroundColor Yellow
Write-Host "Khi chay, app tu tao thu muc data/ ben canh file EXE de luu session va cau hinh." -ForegroundColor Yellow
