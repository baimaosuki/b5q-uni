"""Historical input comparisons across the owner-authorized main migration.

Only the exact published branch-filter edit is normalized. Review24 separately
freezes all70 current bytes, so this does not waive any build-input check.
"""
import hashlib
from pathlib import Path
OLD_WORKFLOW='50360d5872a0271fc7817db7dcc27b3afdd506ee81cc66abcee6de992ddbd2dd'
MAIN_WORKFLOW='b7969518de2628810439d0b7456933b7815f1fa10174ef09619dc5bab4f0c11c'
def protected_digest(path):
    path=Path(path);raw=path.read_bytes();digest=hashlib.sha256(raw).hexdigest()
    if path.name=='b5q-p0-p5.yml' and digest==MAIN_WORKFLOW:
        old=raw.replace(b'branches: [main]',b'branches: [codex/b5q-p0-p5]',1)
        assert hashlib.sha256(old).hexdigest()==OLD_WORKFLOW
        return OLD_WORKFLOW
    return digest
