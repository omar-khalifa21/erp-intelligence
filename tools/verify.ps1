$ErrorActionPreference = "Stop"

python -m pytest
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

python -m ruff check .
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

python -m mypy sugarmesh
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

python -m sugarmesh.simulator --work artifacts/verify-simulator --output artifacts/verify-report
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

python -c "import json,pathlib; committed=json.loads(pathlib.Path('research/simulator-v1/raw-results.json').read_text(encoding='utf-8')); fresh=json.loads(pathlib.Path('artifacts/verify-report/raw-results.json').read_text(encoding='utf-8')); assert len(committed['results']) == 15; assert all(x['passed'] for x in committed['results']); assert all(x['passed'] for x in fresh['results']); print('committed and fresh simulator evidence verified')"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Output "SugarMesh local verification passed."

