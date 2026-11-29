"""Prepare the pinned RamBlock driver for full and incremental storage builds."""
from pathlib import Path
import shutil,subprocess

def prepare_source(source,destination):
    source,destination=Path(source),Path(destination)
    destination.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(source,destination)
    # UniXNU/RamBlock#5: publish the persistent native container only after
    # IOBSD and store readiness; never reset its bitmap on an Install request.
    upstream=Path(__file__).resolve().parents[1]/'patches/components/ramblock-native-container.patch'
    subprocess.run(['patch','--batch','--fuzz=0',str(destination)],
                   input=upstream.read_bytes(),check=True)
    for name in ('b5q-volatile-data-4g.patch','b5q-storage-provider.patch'):
        subprocess.run(['patch','--batch','--fuzz=0',str(destination)],
                       input=Path(__file__).with_name(name).read_bytes(),check=True)
    patch=Path(__file__).resolve().parents[1]/'patches/components/ramblock-internal-media.patch'
    subprocess.run(['patch','--batch','--fuzz=0',str(destination)],input=patch.read_bytes(),check=True)
    shutdown=Path(__file__).resolve().parents[1]/'patches/components/ramblock-native-shutdown.patch'
    subprocess.run(['patch','--batch','--fuzz=0',str(destination)],input=shutdown.read_bytes(),check=True)
    return destination
