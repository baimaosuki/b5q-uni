// Read native APFS superblocks from a regular image only. No device or writes.
#include <ApfsLib/ApfsContainer.h>
#include <ApfsLib/Device.h>
#include <cstdint>
#include <filesystem>
#include <iomanip>
#include <iostream>
#include <memory>

static void identifier(const uint8_t *p) {
    static const char digits[]="0123456789abcdef";
    for(unsigned n=0;n<16;++n) {
        if(n==4||n==6||n==8||n==10)std::cout<<'-';
        std::cout<<digits[p[n]>>4]<<digits[p[n]&15];
    }
}
int main(int argc,char **argv) {
    if(argc!=2||!std::filesystem::is_regular_file(argv[1]))return 2;
    std::unique_ptr<Device> device(Device::OpenDevice(argv[1]));
    if(!device)return 3;
    ApfsContainer container(device.get(),0,device->GetSize());
    if(!container.Init())return 4;
    unsigned found=0;
    for(unsigned n=0;n<100;++n) {
        apfs_superblock_t sb{};
        if(!container.GetVolumeInfo(n,sb))continue;
        ++found;
        std::cout<<"index="<<n<<" role="<<uint16_t(sb.apfs_role)
                 <<" snapshots="<<uint64_t(sb.apfs_num_snapshots)
                 <<" incompat="<<uint64_t(sb.apfs_incompatible_features)
                 <<" flags="<<uint64_t(sb.apfs_fs_flags)
                 <<" integrity_oid="<<uint64_t(sb.apfs_integrity_meta_oid)
                 <<" uuid=";
        identifier(sb.apfs_vol_uuid);std::cout<<" group=";
        identifier(sb.apfs_volume_group_id);std::cout<<'\n';
    }
    return found?0:5;
}
