<#
  스마트 미니팩토리 — 로컬 PC 한 번에 실행 (Windows PowerShell 5.1 이상)

  하는 일
   1) Python 3.11+ / Node.js 20.19+ 확인. 없으면 프로젝트 안 .runtime\ 에 '포터블'로 자동 설치
      - Python: NuGet 공식 패키지(python, PSF 서명) — 관리자 권한 · 시스템 등록 없음
      - Node.js: nodejs.org 공식 zip — SHASUMS256 해시와 서명 확인
   2) 파이썬 가상환경(.venv) · 패키지, 웹 패키지 설치(바뀐 경우에만)
   3) 웹 화면 빌드(web\dist, 소스가 바뀐 경우에만)
   4) DB 준비(마이그레이션 + 기준정보). 모든 데이터는 data\ 폴더(SQLite · 이미지 · 파형 · 모델)
   5) 통합 서버 실행(API + 화면 + 시뮬레이터, 한 포트) → 브라우저로 /site(현장 2분할) 열기. 끄려면 Ctrl+C

  사용: run.bat [포트] [-Lan] [-Rebuild] [-NoLaunch]   (기본 포트 9845, 사용 중이면 9846~9865)
        -Lan       같은 네트워크의 다른 PC(강의실)에서도 접속 허용(0.0.0.0)
        -Rebuild   웹 화면을 다시 빌드
        -NoLaunch  설치 · 준비만 하고 서버는 띄우지 않음(점검용, MINIFACTORY_NO_LAUNCH=1 과 같음)
        -Demo      서버 없는 정적 데모(run-demo.bat)
#>
param(
  [int]$Port = 0,
  [switch]$Lan,
  [switch]$Rebuild,
  [switch]$NoLaunch,
  [switch]$Demo,
  [switch]$OnlyRuntime,          # (점검용) 런타임 설치까지만
  [string]$RuntimeDir = '',      # (점검용) 포터블 런타임 위치
  [switch]$ForcePortable         # (점검용) 설치된 Python/Node 가 있어도 포터블 사용
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
if (-not $RuntimeDir) { $RuntimeDir = Join-Path $Root '.runtime' }
$Downloads = Join-Path $RuntimeDir 'downloads'
if ($env:MINIFACTORY_NO_LAUNCH -eq '1') { $NoLaunch = $true }

function Write-Step($n, $text) { Write-Host "[$n] $text" -ForegroundColor Cyan }
function Fail($text) { Write-Host "[오류] $text" -ForegroundColor Red; exit 1 }

function Get-File($url, $dest) {
  New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null
  Write-Host "    내려받는 중: $url"
  Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $dest
}

function Assert-Signed($file, $publisherPattern) {
  $sig = Get-AuthenticodeSignature $file
  if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch $publisherPattern) {
    Fail "서명 확인 실패: $file ($($sig.Status), $($sig.SignerCertificate.Subject))"
  }
}

# --- Python ---------------------------------------------------------------
function Test-Python($exe, [string[]]$pre = @()) {
  try {
    $out = & $exe @pre -c "import sys;print(sys.version_info[0]*100+sys.version_info[1]);print(sys.executable)" 2>$null
    if ($LASTEXITCODE -ne 0 -or -not $out) { return $null }
    $lines = @($out)
    if ([int]$lines[0] -ge 311) { return $lines[1].Trim() }
  } catch { }
  return $null
}

function Find-Python {
  $portable = Join-Path $RuntimeDir 'python\tools\python.exe'
  if (Test-Path $portable) { $p = Test-Python $portable; if ($p) { return $p } }
  if ($ForcePortable) { return $null }
  if (Get-Command py -ErrorAction SilentlyContinue) {
    foreach ($v in '-3.13', '-3.12', '-3.11') { $p = Test-Python 'py' @($v); if ($p) { return $p } }
  }
  if (Get-Command python -ErrorAction SilentlyContinue) {
    $p = Test-Python 'python'
    if ($p -and $p -notmatch 'WindowsApps') { return $p }
  }
  return $null
}

function Install-Python {
  # NuGet 'python' 패키지: 설치 프로그램 없이 압축만 푸는 전체 Python(venv · pip 포함, PSF 서명)
  $index = Invoke-RestMethod 'https://api.nuget.org/v3-flatcontainer/python/index.json'
  $ver = @($index.versions | Where-Object { $_ -match '^3\.12\.\d+$' } |
           Sort-Object { [version]$_ })[-1]
  if (-not $ver) { Fail 'NuGet 에서 Python 3.12 패키지를 찾지 못했습니다.' }
  $pkg = Join-Path $Downloads "python.$ver.nupkg"
  if (-not (Test-Path $pkg)) { Get-File "https://api.nuget.org/v3-flatcontainer/python/$ver/python.$ver.nupkg" $pkg }
  $dest = Join-Path $RuntimeDir 'python'
  if (Test-Path $dest) { Remove-Item -Recurse -Force $dest }
  $zip = "$pkg.zip"; Copy-Item $pkg $zip -Force
  Expand-Archive -Path $zip -DestinationPath $dest -Force
  Remove-Item $zip
  $exe = Join-Path $dest 'tools\python.exe'
  Assert-Signed $exe 'Python Software Foundation'
  Write-Host "    Python $ver 설치: $dest (포터블)"
  return (Test-Python $exe)
}

# --- Node.js --------------------------------------------------------------
function Test-Node($exe) {
  try {
    $v = (& $exe -v 2>$null)
    if ($LASTEXITCODE -ne 0 -or -not $v) { return $false }
    $ver = [version]($v.Trim().TrimStart('v'))
    # Vite 8: Node 20.19+ 또는 22.12+
    return (($ver.Major -eq 20 -and $ver.Minor -ge 19) -or ($ver.Major -eq 22 -and $ver.Minor -ge 12) -or $ver.Major -ge 23)
  } catch { return $false }
}

function Find-Node {
  $portable = Join-Path $RuntimeDir 'node'
  if (Test-Path (Join-Path $portable 'node.exe')) {
    if (Test-Node (Join-Path $portable 'node.exe')) { return $portable }
  }
  if ($ForcePortable) { return $null }
  $cmd = Get-Command node -ErrorAction SilentlyContinue
  if ($cmd -and (Test-Node $cmd.Source)) { return (Split-Path $cmd.Source) }
  return $null
}

function Install-Node {
  $list = Invoke-RestMethod 'https://nodejs.org/dist/index.json'
  $rel = @($list | Where-Object { $_.lts -and $_.version -like 'v22.*' })[0]
  if (-not $rel) { Fail 'nodejs.org 에서 Node 22 LTS 를 찾지 못했습니다.' }
  $v = $rel.version
  $name = "node-$v-win-x64"
  $zip = Join-Path $Downloads "$name.zip"
  if (-not (Test-Path $zip)) { Get-File "https://nodejs.org/dist/$v/$name.zip" $zip }
  $sums = Invoke-WebRequest -UseBasicParsing "https://nodejs.org/dist/$v/SHASUMS256.txt"
  $line = ($sums.Content -split "`n") | Where-Object { $_ -match " $name\.zip\s*$" } | Select-Object -First 1
  if (-not $line) { Fail "SHASUMS256 에 $name.zip 항목이 없습니다." }
  $expected = ($line -split '\s+')[0].ToLower()
  $actual = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
  if ($expected -ne $actual) { Remove-Item $zip; Fail "Node 내려받기 해시 불일치($name.zip). 다시 실행하세요." }
  $tmp = Join-Path $RuntimeDir 'node-tmp'
  if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
  Expand-Archive -Path $zip -DestinationPath $tmp -Force
  $dest = Join-Path $RuntimeDir 'node'
  if (Test-Path $dest) { Remove-Item -Recurse -Force $dest }
  Move-Item (Join-Path $tmp $name) $dest
  Remove-Item -Recurse -Force $tmp
  Assert-Signed (Join-Path $dest 'node.exe') 'OpenJS Foundation'
  Write-Host "    Node.js $v 설치: $dest (포터블)"
  return $dest
}

# --- 1) 런타임 ---------------------------------------------------------------
Write-Step '1/5' 'Python · Node.js 확인'
$py = Find-Python
if (-not $py -and -not $Demo) { Write-Host '    Python 3.11+ 이 없어 자동 설치합니다.'; $py = Install-Python }
if (-not $py -and -not $Demo) { Fail 'Python 을 준비하지 못했습니다.' }
$nodeDir = Find-Node
if (-not $nodeDir) { Write-Host '    Node.js 20.19+ 가 없어 자동 설치합니다.'; $nodeDir = Install-Node }
$env:PATH = "$nodeDir;$env:PATH"
if ($py) { Write-Host "    Python: $py" }
Write-Host "    Node.js: $(& (Join-Path $nodeDir 'node.exe') -v) ($nodeDir)"
if ($OnlyRuntime) { exit 0 }

function Get-Stamp([string[]]$paths) {
  $sha = [Security.Cryptography.SHA256]::Create()
  $text = ($paths | ForEach-Object { if (Test-Path $_) { Get-Content -Raw $_ } }) -join "`n"
  return [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($text))).Replace('-', '')
}

function Install-WebPackages {
  $stampFile = 'web\node_modules\.minifactory-stamp'
  $stamp = Get-Stamp @('web\package.json', 'web\package-lock.json')
  if ((Test-Path $stampFile) -and ((Get-Content -Raw $stampFile).Trim() -eq $stamp)) {
    Write-Host '    웹 패키지: 설치되어 있음'; return
  }
  Write-Host '    웹 패키지를 설치합니다(처음 · 변경 시)...'
  Push-Location web
  try { & npm.cmd ci --no-audit --no-fund; if ($LASTEXITCODE -ne 0) { Fail 'npm ci 실패' } }
  finally { Pop-Location }
  Set-Content -Path $stampFile -Value $stamp -Encoding ascii
}

function Get-WebSourceTime {
  $items = @(Get-ChildItem -Recurse -File web\src, web\public) + @(Get-Item web\index.html, web\vite.config.ts, web\package-lock.json)
  return ($items | Measure-Object -Property LastWriteTimeUtc -Maximum).Maximum
}

# --- 정적 데모(run-demo.bat) ---------------------------------------------------
if ($Demo) {
  Write-Step '2/3' '웹 패키지'
  Install-WebPackages
  Write-Step '3/3' '정적 데모 빌드 · 실행(서버 없음, 데이터는 이 브라우저에만 저장)'
  Push-Location web
  try {
    $env:VITE_DEMO = '1'; $env:VITE_BASE = './'
    & npm.cmd run build -- --outDir dist-demo; if ($LASTEXITCODE -ne 0) { Fail '데모 빌드 실패' }
    Copy-Item dist-demo\index.html dist-demo\404.html -Force
    Remove-Item Env:VITE_DEMO, Env:VITE_BASE
    if ($NoLaunch) { Write-Host '    점검 모드: 실행은 건너뜁니다'; exit 0 }
    & npx.cmd vite preview --outDir dist-demo --port 4173 --open /dashboard
  } finally { Pop-Location }
  exit 0
}

# --- 2) 파이썬 패키지 ----------------------------------------------------------
Write-Step '2/5' '파이썬 가상환경 · 패키지'
$venvPy = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path $venvPy)) {
  & $py -m venv .venv; if ($LASTEXITCODE -ne 0) { Fail '가상환경을 만들지 못했습니다.' }
}
$reqFiles = @('requirements-dev.txt') + @(Get-ChildItem services\*\pyproject.toml | ForEach-Object FullName)
$pyStamp = Get-Stamp $reqFiles
$pyStampFile = '.venv\.minifactory-stamp'
if ((Test-Path $pyStampFile) -and ((Get-Content -Raw $pyStampFile).Trim() -eq $pyStamp)) {
  Write-Host '    파이썬 패키지: 설치되어 있음'
} else {
  Write-Host '    파이썬 패키지를 설치합니다(처음 · 변경 시, 몇 분 걸릴 수 있음)...'
  & $venvPy -m pip install --disable-pip-version-check -q -r requirements-dev.txt
  if ($LASTEXITCODE -ne 0) { Fail 'pip 설치 실패' }
  Set-Content -Path $pyStampFile -Value $pyStamp -Encoding ascii
}

# --- 3) 웹 ------------------------------------------------------------------
Write-Step '3/5' '웹 화면'
Install-WebPackages
$distIndex = 'web\dist\index.html'
$needBuild = $Rebuild -or -not (Test-Path $distIndex) -or ((Get-Item $distIndex).LastWriteTimeUtc -lt (Get-WebSourceTime))
if ($needBuild) {
  Write-Host '    웹 화면을 빌드합니다...'
  Push-Location web
  try { & npm.cmd run build; if ($LASTEXITCODE -ne 0) { Fail '웹 빌드 실패' } }
  finally { Pop-Location }
} else { Write-Host '    웹 화면: 최신 빌드 사용' }

# --- 4) 데이터 · DB --------------------------------------------------------------
Write-Step '4/5' '데이터 · DB 준비 (data\ 폴더)'
$dotenv = if (Test-Path '.env') { Get-Content '.env' } else { @() }
function Set-Default($name, $value) {
  # 환경변수나 .env 에 이미 있으면 그대로 둠(.env 가 우선)
  $inEnv = [Environment]::GetEnvironmentVariable($name)
  $inFile = $dotenv | Where-Object { $_ -match "^\s*$name\s*=" }
  if (-not $inEnv -and -not $inFile) { Set-Item -Path "Env:$name" -Value $value }
}
New-Item -ItemType Directory -Force data | Out-Null
Set-Default 'DATABASE_URL' 'sqlite:///./data/factory.db'
Set-Default 'OBJECT_DIR' './data/objects'
Set-Default 'HW_MODE' 'sim'
# 설비는 시작과 동시에 움직이지 않고, 생산계획(작업지시)이 시작되면 그 설비만 기동합니다.
Set-Default 'SIM_AUTOSTART' 'false'
$env:WEB_DIST = (Join-Path $Root 'web\dist')
$env:PYTHONIOENCODING = 'utf-8'
& $venvPy -m alembic -c db/alembic.ini upgrade head; if ($LASTEXITCODE -ne 0) { Fail 'DB 마이그레이션 실패' }
& $venvPy db\seed\seed.py; if ($LASTEXITCODE -ne 0) { Fail '기준정보 입력 실패' }

# --- 5) 실행 -----------------------------------------------------------------
function Test-PortFree([int]$p) {
  try { $l = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Any, $p); $l.Start(); $l.Stop(); return $true }
  catch { return $false }
}
if ($Port -eq 0) {
  $Port = 9845
  if (-not (Test-PortFree $Port)) {
    $Port = (9846..9865 | Where-Object { Test-PortFree $_ } | Select-Object -First 1)
    if (-not $Port) { Fail '9845~9865 에 빈 포트가 없습니다.' }
  }
} elseif (-not (Test-PortFree $Port)) { Fail "포트 $Port 가 사용 중입니다." }
$env:PORT = "$Port"
$hostAddr = if ($Lan) { '0.0.0.0' } else { '127.0.0.1' }
$url = "http://localhost:$Port"
Write-Step '5/5' "서버 실행: $url  (화면 /dashboard · /line · /site · /erp · /mes · /ops, API 문서 /docs)"
Write-Host "    데이터: $Root\data   끄려면 이 창에서 Ctrl+C" -ForegroundColor Yellow
if ($Lan) { Write-Host '    -Lan: 같은 네트워크의 다른 PC 에서 http://<이 PC의 IP>:' $Port ' 로 접속(방화벽 허용 필요)' }
if ($NoLaunch) { Write-Host "    점검 모드: 실행은 건너뜁니다(포트 $Port)"; exit 0 }

# 서버가 준비되면 기본 브라우저로 /site(현장 2분할)를 엽니다(별도 숨김 프로세스, 최대 3분 대기).
# 준비 확인은 127.0.0.1 로 합니다: Windows PowerShell 은 localhost 를 IPv6(::1)로 먼저 시도하는데
# 서버는 IPv4(127.0.0.1)에서만 받으므로, localhost 로 확인하면 매번 시간 초과가 나 브라우저가 열리지 않았습니다.
$readyUrl = "http://127.0.0.1:$Port/health/ready"
$open = "for(`$i=0;`$i -lt 180;`$i++){try{Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 '$readyUrl'|Out-Null;Start-Process '$url/site';break}catch{Start-Sleep 1}}"
if ($env:MINIFACTORY_NO_BROWSER -ne '1') {
  Write-Host "    서버가 준비되면 브라우저가 자동으로 열립니다: $url/site" -ForegroundColor Green
  Start-Process -WindowStyle Hidden powershell -ArgumentList '-NoProfile', '-Command', $open | Out-Null
}
& $venvPy -m uvicorn factory_app.main:app --host $hostAddr --port $Port
