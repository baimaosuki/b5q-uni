#!/usr/bin/env python3
"""Apply the source-attributed UniXNU#242 backport to the pinned tool tree."""
import argparse
from pathlib import Path
import subprocess


def prepare(core):
    core=Path(core).resolve()
    patch=Path(__file__).resolve().parents[1]/'patches/tools/b5q-review29-native-apfs.patch'
    def apply(*args):
        return subprocess.run(['git','-C',str(core),'apply',*args,str(patch)],
                              capture_output=True,text=True)
    if apply('--reverse','--check').returncode==0:
        return
    checked=apply('--check')
    if checked.returncode:
        raise RuntimeError('Native APFS tools backport does not match pinned tree:\n'+checked.stderr)
    result=apply('--whitespace=nowarn')
    if result.returncode:
        raise RuntimeError(result.stderr)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--unixnu',type=Path,required=True)
    prepare(p.parse_args().unixnu)
