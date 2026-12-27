# Runs against fresh loopback services. Supply local copies of PostgreSQL (with
# its share and lib directories) and the Redis server executable.
param(
    [Parameter(Mandatory)][string]$PostgresDirectory,
    [Parameter(Mandatory)][string]$RedisExecutable,
    [string[]]$TestTargets = @("tests"),
    [switch]$Browser,
    [switch]$RestoreDrill
)
$ErrorActionPreference = "Stop"
$backend = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$pg = Join-Path (Resolve-Path $PostgresDirectory) "bin"
$redis = (Resolve-Path $RedisExecutable).Path
$run = New-Item -ItemType Directory (Join-Path $env:TEMP ("payrecover-validation-" + [guid]::NewGuid()))
$password = [guid]::NewGuid().ToString("N")
$passwordFile = Join-Path $run "init-password"
$pgStarted = $false
$dataDir = "$run/db"
$redisProcess = $null
$variables = @("PAYRECOVER_TEST_POSTGRES_URL", "PAYRECOVER_TEST_REDIS_URL", "CELERY_BROKER_URL",
    "DATABASE_URL", "DOCUMENT_STORAGE_DIR", "AP_LAB_BROWSER_CHANNEL", "GROQ_API_KEY",
    "BOLNA_API_KEY", "S3_ENDPOINT", "PYTHON_DOTENV_DISABLED") + (1..10 | ForEach-Object { "GROQ_API_KEY$_" })
$original = @{}
foreach ($name in $variables) { $original[$name] = [Environment]::GetEnvironmentVariable($name) }
Push-Location -LiteralPath $backend
try {
    Set-Content $passwordFile $password -Encoding ascii
    & "$pg/initdb.exe" -D "$run/db" -U verifier -A scram-sha-256 "--pwfile=$passwordFile" --locale=C -E UTF8
    if ($LASTEXITCODE) { throw "Database initialization failed" }
    Remove-Item -LiteralPath $passwordFile
    & "$pg/pg_ctl.exe" -D "$run/db" -l "$run/postgres.log" -o "-h 127.0.0.1 -p 55673" -w start
    if ($LASTEXITCODE) { throw "PostgreSQL startup failed" }
    $pgStarted = $true
    $redisProcess = Start-Process $redis -ArgumentList @("--bind","127.0.0.1","--port","56387","--requirepass",$password) -WorkingDirectory $run.FullName -WindowStyle Hidden -PassThru
    $env:PAYRECOVER_TEST_POSTGRES_URL = "postgresql+psycopg://verifier:${password}@127.0.0.1:55673/postgres"
    $env:PAYRECOVER_TEST_REDIS_URL = "redis://:${password}@127.0.0.1:56387/0"
    $env:DATABASE_URL = $env:PAYRECOVER_TEST_POSTGRES_URL
    $env:CELERY_BROKER_URL = $env:PAYRECOVER_TEST_REDIS_URL
    $env:DOCUMENT_STORAGE_DIR = Join-Path $run "evidence"
    $env:PYTHON_DOTENV_DISABLED = "1"
    $env:GROQ_API_KEY = ""
    $env:BOLNA_API_KEY = ""
    Remove-Item Env:S3_ENDPOINT -ErrorAction SilentlyContinue
    foreach ($index in 1..10) { [Environment]::SetEnvironmentVariable("GROQ_API_KEY$index", $null) }
    if ($Browser) { $env:AP_LAB_BROWSER_CHANNEL = "chrome" }
    & ./.venv/Scripts/python.exe -m pytest @TestTargets -ra --tb=short --durations=5 -o faulthandler_timeout=90
    if ($LASTEXITCODE) { throw "Integration tests failed" }
    if ($Browser) {
        & ./.venv/Scripts/python.exe ./tools/verification/verify_phase6_ui.py --postgres
        if ($LASTEXITCODE) { throw "Buyer and supplier browser verification failed" }
    }
    if ($RestoreDrill) {
        & ./.venv/Scripts/python.exe ./tools/verification/phase7_restore_probe.py seed "$run/manifest.json"
        if ($LASTEXITCODE) { throw "Could not seed restore drill" }
        & "$pg/pg_ctl.exe" -D $dataDir -m fast -w stop
        if ($LASTEXITCODE) { throw "Could not quiesce PostgreSQL" }
        $pgStarted = $false
        $clock = [Diagnostics.Stopwatch]::StartNew()
        Copy-Item $dataDir "$run/restored-db" -Recurse
        Copy-Item $env:DOCUMENT_STORAGE_DIR "$run/restored-evidence" -Recurse
        $env:DOCUMENT_STORAGE_DIR = "$run/restored-evidence"
        $dataDir = "$run/restored-db"
        & "$pg/pg_ctl.exe" -D $dataDir -l "$run/restore.log" -o "-h 127.0.0.1 -p 55673" -w start
        if ($LASTEXITCODE) { throw "Restored PostgreSQL failed to start" }
        $pgStarted = $true
        & ./.venv/Scripts/python.exe ./tools/verification/phase7_restore_probe.py verify "$run/manifest.json"
        if ($LASTEXITCODE) { throw "Restored records failed verification" }
        Write-Output ("Restore and verification took {0:N1} seconds" -f $clock.Elapsed.TotalSeconds)
        & ./.venv/Scripts/python.exe ./tools/verification/phase7_restore_probe.py load "$run/manifest.json"
        if ($LASTEXITCODE) { throw "Load probe failed" }
    }
} finally {
    if (Test-Path -LiteralPath $passwordFile) { Remove-Item -LiteralPath $passwordFile }
    if ($redisProcess -and !$redisProcess.HasExited) { Stop-Process -Id $redisProcess.Id }
    if ($pgStarted) { & "$pg/pg_ctl.exe" -D $dataDir -m fast -w stop }
    foreach ($name in $variables) { [Environment]::SetEnvironmentVariable($name, $original[$name]) }
    Pop-Location
}
