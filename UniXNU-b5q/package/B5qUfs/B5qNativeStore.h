// SPDX-License-Identifier: BSD-2-Clause-Patent
// Board adapter for UniXNU/ShengUfs#10's native_ufs_store_* contract.
// Keep the b5q UFS queue, FUA, locks and firmware-owned SMMU unchanged.
// Included once after B5qDataBlock.h in B5qUfs.cpp.
namespace {
static bool nativeStoreOpened=false;
static bool b5qNativeStoreStart() {
 uint8_t block[4096],hash[32];
 if(!nativeStore.valid || host.lun!=0 ||
    !readLba(host.lun,B5qUnified::first,1,block) ||
    !equal(block,"SHNGROOT",8) || le32(block+8)!=3 ||
    le32(block+12)!=0 || le64(block+16)!=4096 ||
    !vr_xnu_crypto.sha256(block,4064,hash) || !equal(hash,block+4064,32))return false;
 for(unsigned i=24;i<4064;++i)if(block[i])return false;
 dataVolume={};dataVolume.first=B5qUnified::storeFirst;
 dataVolume.blocks=B5qUnified::windowBlocks;dataVolume.valid=true;
 if(!b5qDataAllocate())return false;
 // An initial superblock is required. RamBlock independently checks the
 // SHNGDATA header/seed digest and presence bitmap before publishing root.
 if(dataIo(B5qData::Direction::Read,1+B5qUnified::bitmapBlocks,1,block) ||
    !B5qUnified::container(block,nativeStore))return false;
 IOLog("B5qUfs: native store [%llu,%llu] APFS-bytes=%llu tail-reserve=10737418240 FUA=1\n",
  B5qUnified::storeFirst,B5qUnified::last,B5qUnified::logicalBytes);
 return true;
}
extern "C" unsigned native_ufs_store_mode(void) {
 return nativeContainer?2:0;
}
extern "C" unsigned native_ufs_store_gpt_check(void) {
 if(!nativeContainer || !nativeStore.valid || !host.selected || host.poisoned)return 1;
 uint8_t block[4096],hash[32],cdb[16];
 if(!readCdb(cdb,1,1) || command(host.lun,cdb,4096,block)!=0)return 2;
 if(!vr_xnu_crypto.sha256(block,4096,hash) || !equal(hash,nativeGptHash,32))return 3;
 Gpt g{};if(!header(block,host.capacity[host.lun],g))return 3;
 const size_t bytes=(size_t(g.count)*g.stride+4095)&~size_t(4095);
 auto *table=static_cast<uint8_t *>(IOMalloc(bytes));if(!table)return 4;
 bool ok=true;
 for(size_t at=0;at<bytes;) {
  const uint32_t take=uint32_t(bytes-at>maxTransfer?maxTransfer:bytes-at);
  if(!readCdb(cdb,g.entriesLba+at/4096,take/4096) || command(host.lun,cdb,take,table+at)!=0){ok=false;break;}
  at+=take;
 }
 B5qUnified::Store checked;
 if(ok)ok=B5qUnified::select(block,table,host.capacity[host.lun],checked);
 IOFree(table,bytes);return ok?0:5;
}
extern "C" int native_ufs_store_open(uint64_t blocks,uint64_t *first,const char **why) {
 const char *reason="";
 if(!nativeContainer || !dataVolume.valid)reason="native store unavailable";
 else if(nativeStoreOpened)reason="already open";
 else if(blocks!=B5qUnified::windowBlocks)reason="native window size mismatch";
 else if(native_ufs_store_gpt_check())reason="GPT changed";
 else {nativeStoreOpened=true;if(first)*first=B5qUnified::storeFirst;}
 if(why)*why=reason;return !*reason;
}
static int b5qNativeStoreIo(B5qData::Direction direction,uint64_t block,uint32_t count,void *data) {
 if(!nativeStoreOpened || !nativeContainer)return 0;
 if(direction==B5qData::Direction::Sync)return dataIo(direction,0,0,nullptr)==kIOReturnSuccess;
 uint64_t lba;
 if(!data || !B5qData::absolute(dataVolume,block,count,lba) || lba<B5qUnified::storeFirst ||
    lba>B5qUnified::last || count>B5qUnified::last-lba+1)return 0;
 auto *p=static_cast<uint8_t *>(data);
 while(count) {
  uint32_t take=count>kXferMax/4096?kXferMax/4096:count;
  if(dataIo(direction,block,take,p))return 0;
  count-=take;block+=take;p+=take*4096;
 }
 return 1;
}
extern "C" int native_ufs_store_read(uint64_t b,uint32_t n,void *p) {
 return b5qNativeStoreIo(B5qData::Direction::Read,b,n,p);
}
extern "C" int native_ufs_store_write(uint64_t b,uint32_t n,const void *p) {
 return b5qNativeStoreIo(B5qData::Direction::Write,b,n,const_cast<void *>(p));
}
// Keep the upstream optional ABI linkable. b5q has no non-FUA writer: even
// this entry completes through the real FUA transport. Native RamBlock forces
// fuaRequested(), so it never advertises or enables cached writeback.
extern "C" int native_ufs_store_write_cached(uint64_t b,uint32_t n,const void *p) {
 return native_ufs_store_write(b,n,p);
}
extern "C" int native_ufs_store_sync(void) {
 return b5qNativeStoreIo(B5qData::Direction::Sync,0,0,nullptr);
}
}
