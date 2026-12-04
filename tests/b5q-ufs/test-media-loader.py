#!/usr/bin/env python3
from pathlib import Path
import argparse,re,subprocess,tempfile
R=Path(__file__).resolve().parents[2]
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--loader',type=Path,default=R/'UniXNU/drivers/DarwinBoot',help='Isolated pinned loader with Samsung handoff applied')
loader=p.parse_args().loader.resolve()
with tempfile.TemporaryDirectory(prefix='b5q-media-loader-')as td:
    target=Path(td)/'test';source=Path(__file__).with_suffix('.c')
    # Execute the production ownership predicate too, when testing the
    # Samsung adapter. Neither DMA owner permits default BS reclamation.
    text=(loader/'DarwinBootPkg/Driver/DarwinBoot.c').read_text()
    if (loader/'DarwinBootPkg/Driver/B5qUsbDmaLoader.h').exists():
        match,=re.findall(r'^  OutsideBootServices = .*?;',text,re.M|re.S)
        fixture=source.read_text().replace('int main(void)','int media_main(void)')
        fixture+='\nstatic int bsDisabled;\nstatic int DarwinBootArgDisabled(const char*a,const char*b){(void)a;(void)b;return bsDisabled;}\n'
        fixture+='''
int main(void){
 assert(!media_main());
 for(unsigned bits=0;bits<16;bits++){
  struct{UINTN Ready;}UsbAdt={bits&1?0:MAX_UINTN},DpAdt={bits&2?0:MAX_UINTN};
  UINTN OutsideOffset=bits&4?0:MAX_UINTN;const char*CommandLine="";BOOLEAN OutsideBootServices;
  bsDisabled=(bits&8)!=0;
  PREDICATE
  assert(OutsideBootServices==((bits&7)==4&&!(bits&8)));
 }
 puts("PASS Samsung USB/DP DMA owners block Boot Services outside reclamation");
}
'''.replace('PREDICATE',match.strip())
        source=Path(td)/'test.c';source.write_text(fixture)
    subprocess.run(['cc','-std=c11','-O1','-g','-fsanitize=address,undefined',
        '-I'+str(loader/'DarwinBootPkg/Driver'),'-I'+str(R/'tests/b5q-ufs'),
        '-I'+str(R/'uefi-b5q/Platforms/Samsung/b5qPkg/Drivers/B5qHandoffDxe'),
        str(source),'-o',str(target)],check=True)
    subprocess.run([str(target)],check=True)
