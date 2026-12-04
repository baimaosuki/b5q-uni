"""Samsung handoff adaptation for the selected generic DarwinBoot driver."""
from pathlib import Path
import subprocess

REVISION = '59fcf5d493a579d1a8a81b758a06686ff23f3910'


def prepare(loader):
    loader = Path(loader).resolve()
    revision = subprocess.check_output(['git', '-C', loader, 'rev-parse', 'HEAD'], text=True).strip()
    if revision != REVISION:
        raise ValueError('DarwinBoot pin mismatch')
    patch = Path(__file__).resolve().parents[1] / 'patches/components/darwinboot-samsung-handoff.patch'
    if subprocess.run(['git', '-C', loader, 'apply', '--reverse', '--check', patch], capture_output=True).returncode:
        subprocess.run(['git', '-C', loader, 'apply', '--check', patch], check=True)
        subprocess.run(['git', '-C', loader, 'apply', patch], check=True)
    return loader
