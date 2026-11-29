// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included once by B5qUfs.cpp. Root/Data/journal share upstream slot ownership;
// each caller proves its own immutable read or mutable write window first.
#include <IOKit/IOMessage.h>
#include <IOKit/pwr_mgt/RootDomain.h>
namespace {
static uint8_t dataSeedDigest[32]={};
static B5qData::Volume dataVolume;
static unsigned dataFlushed=0;
static IOReturn dataIo(B5qData::Direction direction,uint64_t block,uint32_t count,
                      uint8_t *buffer) {
 if(!dataRequested||!dataVolume.valid||host.lun!=0||host.poisoned||gHost.poisoned)return kIOReturnNotReady;
 IOReturn result=kIOReturnBadArgument;
 if(direction==B5qData::Direction::Sync) {
  if(block||count)return result;
  result=hostSyncCache();
 }else {
  uint64_t lba;
  if(!buffer||!B5qData::absolute(dataVolume,block,count,lba)||count>kXferMax/4096)return result;
  if(direction==B5qData::Direction::Read)result=hostRead4k(host.lun,lba,count,buffer);
  else if(direction==B5qData::Direction::Write) {
   __atomic_store_n(&dataFlushed,0U,__ATOMIC_RELEASE);
   result=hostWrite4k(host.lun,lba,count,buffer,true);
  }
 }
 if(direction==B5qData::Direction::Sync)__atomic_store_n(&dataFlushed,result?2U:1U,__ATOMIC_RELEASE);
 return result;
}

static IOReturn dataFlush() {
 return dataIo(B5qData::Direction::Sync,0,0,nullptr);
}
}
class B5qDataBlock:public IOBlockStorageDevice {
 OSDeclareDefaultStructors(B5qDataBlock)
 IOLock *bufferLock=nullptr;
 uint8_t *bounce=nullptr;
 bool online=false;
public:
 bool seedInfo(const char *uuid,uint64_t *base,uint64_t *bytes,uint8_t hash[32]) {
  return B5qData::seed(dataVolume,online,uuid,dataSeedDigest,base,bytes,hash);
 }
 bool start(IOService *p) override {
  if(!dataVolume.valid || !IOBlockStorageDevice::start(p))return false;
  bufferLock=IOLockAlloc();bounce=static_cast<uint8_t *>(IOMalloc(maxTransfer));
  if(!bufferLock || !bounce)return false;
  PMinit();
  IOPMrootDomain *power=IOService::getPMRootDomain();
  if(!power || power->addPowerChild(this)!=kIOReturnSuccess) {PMstop();return false;}
  online=true;registerService();return true;
 }
 void free() override {PMstop();if(bounce)IOFree(bounce,maxTransfer);if(bufferLock)IOLockFree(bufferLock);IOBlockStorageDevice::free();}
 void systemWillShutdown(IOOptionBits specifier) override {
  IOLog("B5qData: shutdown specifier=%x stage=driver-notify writes=FUA-still-accepted\n",specifier);
  __atomic_store_n(&nabu_log_stopping,true,__ATOMIC_RELEASE);
  IOReturn status=dataFlush();
  IOLog("B5qData: shutdown flush=%x stage=before-platform-transition\n",status);
  IOBlockStorageDevice::systemWillShutdown(specifier);
 }
 IOReturn doEjectMedia() override{return kIOReturnUnsupported;}
 IOReturn doFormatMedia(UInt64) override{return kIOReturnUnsupported;}
 UInt32 doGetFormatCapacities(UInt64 *,UInt32) const override{return 0;}
 char *getVendorString() override{return const_cast<char *>("Samsung b5q");}
 char *getProductString() override{return const_cast<char *>("B5q Persistent Data");}
 char *getRevisionString() override{return const_cast<char *>("1");}
 char *getAdditionalDeviceInfoString() override{return const_cast<char *>("GPT+root-bound APFS Data");}
 IOReturn reportBlockSize(UInt64 *p) override{*p=4096;return 0;}
 IOReturn reportMaxValidBlock(UInt64 *p) override{*p=dataVolume.blocks-1;return 0;}
 IOReturn reportEjectability(bool *p) override{*p=false;return 0;}
 IOReturn reportRemovability(bool *p) override{*p=false;return 0;}
 IOReturn reportMediaState(bool *p,bool *changed) override{*p=online;if(changed)*changed=false;return 0;}
 IOReturn reportWriteProtection(bool *p) override{*p=false;return 0;}
 IOReturn doSynchronizeCache() override{return dataFlush();}
 IOReturn doSynchronize(UInt64 block,UInt64 count,IOOptionBits) override{
  uint64_t lba;if(count && !B5qData::absolute(dataVolume,block,count,lba))return kIOReturnBadArgument;
  if(!count && block>dataVolume.blocks)return kIOReturnBadArgument;return dataFlush();
 }
 IOReturn getWriteCacheState(bool *p) override{*p=true;return 0;}
 IOReturn setWriteCacheState(bool enabled) override{return enabled?kIOReturnSuccess:dataFlush();}
 IOReturn doAsyncReadWrite(IOMemoryDescriptor *buffer,UInt64 block,UInt64 count,
                          IOStorageAttributes *,IOStorageCompletion *completion) override {
  uint64_t lba;
  if(!online || !buffer || !completion || !completion->action ||
     !B5qData::absolute(dataVolume,block,count,lba) || count>UINT64_MAX/4096 ||
     buffer->getLength()<count*4096)return kIOReturnBadArgument;
  const IODirection direction=buffer->getDirection();
  if(direction!=kIODirectionIn && direction!=kIODirectionOut)return kIOReturnBadArgument;
  IOLockLock(bufferLock);uint64_t done=0;IOReturn status=kIOReturnSuccess;
  while(done<count) {
   unsigned take=unsigned(count-done>32?32:count-done);unsigned bytes=take*4096;
   if(direction==kIODirectionOut && buffer->readBytes(done*4096,bounce,bytes)!=bytes) {status=kIOReturnUnderrun;break;}
   status=dataIo(direction==kIODirectionIn?B5qData::Direction::Read:B5qData::Direction::Write,block+done,take,bounce);
   if(status)break;
   if(direction==kIODirectionIn && buffer->writeBytes(done*4096,bounce,bytes)!=bytes) {status=kIOReturnUnderrun;break;}
   done+=take;
  }
  IOLockUnlock(bufferLock);
  completion->action(completion->target,completion->parameter,status,done*4096);return kIOReturnSuccess;
 }
};
OSDefineMetaClassAndStructors(B5qDataBlock,IOBlockStorageDevice)
extern "C" int native_ram_block_provider_seed(IOService *provider,const char *uuid,
 uint64_t *base,uint64_t *bytes,uint8_t digest[32]) {
 auto *disk=OSDynamicCast(B5qDataBlock,provider);
 return disk&&disk->seedInfo(uuid,base,bytes,digest)?1:0;
}
extern "C" int native_ram_block_volume_seed(const char *,dev_t *,char *,size_t,uint64_t *,uint64_t *,uint8_t *);
namespace {
static bool b5qDataWaitReady() {
 for(unsigned retry=0;retry<1200;++retry) {
  dev_t device;char path[64]={};uint64_t base=0,bytes=0;uint8_t digest[32]={};
  if(native_ram_block_volume_seed(B5qData::volumeUuid,&device,path,sizeof(path),&base,&bytes,digest)&&
     base==0&&bytes==dataVolume.blocks*4096&&equal(digest,dataSeedDigest,32)) {
   IOLog("B5qData: media-ready path=%s bytes=%llu retry=%u unique=1\n",path,(unsigned long long)bytes,retry);
   return true;
  }
  IOSleep(50);
 }
 return false;
}
// Shared upstream slot pool; the caller must first validate its own window.
// Native container mode uses the upstream RamBlock store interface, not the
// legacy B5QDATA1 provider or its fixed Data UUID.
static bool b5qDataAllocate() {
 // Window proof precedes this call; the shared upstream writer checks it
 // on every command. Native and legacy Data use the same pooled transport.
 return dataVolume.valid&&hostStoreOpen(dataVolume.first,dataVolume.blocks);
}

static bool b5qDataStart(IOService *provider) {
 uint8_t header[4096],rootHeader[4096],hash[32];
 if(host.lun!=0 || !B5qData::validIdentity(dataIdentity,host.capacity[host.lun]) ||
    !rootRead(0,4096,rootHeader) || !vr_xnu_crypto.sha256(rootHeader,4096,hash) ||
    !equal(hash,B5qData::rootHeaderSha,32))return false;
 uint8_t cdb[16];if(!readCdb(cdb,dataIdentity.first,1) || command(host.lun,cdb,4096,header)!=0 ||
    !B5qData::open(header,dataIdentity,host.capacity[host.lun],dataVolume))return false;
 if(!vr_xnu_crypto.sha256(header,4096,dataSeedDigest) || !b5qDataAllocate())return false;
 if(dataIo(B5qData::Direction::Read,0,1,header) || !equal(header+32,"NXSB",4) ||
    le32(header+36)!=4096 || le64(header+40)!=dataVolume.blocks || !equal(header+72,dataVolume.container,16))return false;
 auto *disk=new B5qDataBlock;
 if(!disk || !disk->init(static_cast<OSDictionary *>(nullptr)) || !disk->attach(provider) || !disk->start(provider))return false;
 IOLog("B5qData: mode=%u LUN=0 window=[%llu,%llu] blocks=%llu pooled=1 FUA=1 writable=1\n",
  dataIdentity.mode,(unsigned long long)dataVolume.first,(unsigned long long)dataIdentity.last,(unsigned long long)dataVolume.blocks);
 return true;
}
}
extern "C" int b5q_ufs_shutdown_status(void) {
 return dataRequested?int(__atomic_load_n(&dataFlushed,__ATOMIC_ACQUIRE)):1;
}
// Native RamBlock replaces B5qDataBlock as the disk provider. Keep a separate
// power-tree child so shutdown still stops the journal and flushes the store
// before B5qPower checks dataFlushed at the platform transition.
class B5qNativeStorePower:public IOService {
 OSDeclareDefaultStructors(B5qNativeStorePower)
public:
 bool start(IOService *provider) override {
  if(!IOService::start(provider))return false;
  PMinit();
  auto *power=IOService::getPMRootDomain();
  if(!power || power->addPowerChild(this)!=kIOReturnSuccess){PMstop();return false;}
  registerService();return true;
 }
 void systemWillShutdown(IOOptionBits specifier) override {
  __atomic_store_n(&nabu_log_stopping,true,__ATOMIC_RELEASE);
  IOReturn status=dataFlush();
  IOLog("B5qUfs: native shutdown flush=%x specifier=%x\n",status,specifier);
  IOService::systemWillShutdown(specifier);
 }
 void free() override {PMstop();IOService::free();}
};
OSDefineMetaClassAndStructors(B5qNativeStorePower,IOService)
static bool b5qNativeStorePowerStart(IOService *provider) {
 auto *service=new B5qNativeStorePower;
 if(!service)return false;
 if(!service->init()){service->release();return false;}
 if(!service->attach(provider)){service->release();return false;}
 if(!service->start(provider)){service->detach(provider);service->release();return false;}
 service->release();return true;
}
