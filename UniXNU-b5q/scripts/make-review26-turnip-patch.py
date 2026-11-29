#!/usr/bin/env python3
"""Generate the board delta from an already qualified Review25 Mesa prefix."""
from pathlib import Path
import argparse,difflib
p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args()
root=a.source;changes=[]
header='''/* SPDX-License-Identifier: MIT */
#ifndef B5Q_DARWIN_MEMORY_LOG_H
#define B5Q_DARWIN_MEMORY_LOG_H
#ifdef TU_HAS_DARWIN
#include <os/log.h>
/* Unknown VA/type values are UINT64_MAX/UINT32_MAX, never invented zeros.
 * No addresses, contents or authentication material are logged. */
static inline void
b5q_memory_error(const char *stage, unsigned long long used,
                 unsigned long long heap, unsigned long long bytes,
                 unsigned long long va_used, unsigned long long va_holes,
                 unsigned type, int status)
{
   static unsigned failures;
   const unsigned n = __atomic_add_fetch(&failures, 1u, __ATOMIC_RELAXED);
   if (n <= 16 || !(n & 1023))
      os_log_error(OS_LOG_DEFAULT,
         "NativeAdreno allocation: stage=%{public}s used=%llu heap=%llu bytes=%llu va_used=%llu va_holes=%llu type=%u status=%d count=%u",
         stage, used, heap, bytes, va_used, va_holes, type, status, n);
}
#else
#define b5q_memory_error(...) ((void)0)
#endif
#endif
'''
changes.append(('src/freedreno/vulkan/b5q_darwin_memory_log.h','',header))
for name in ['tu_device.cc','tu_knl_darwin.cc']:
 rel='src/freedreno/vulkan/'+name;before=(root/rel).read_text();text=before
 anchor='#include "tu_device.h"';assert text.count(anchor)==1;text=text.replace(anchor,anchor+'\n#include "b5q_darwin_memory_log.h"')
 if name=='tu_device.cc':
  anchor='''      const uint64_t requested_bytes = bo->size;
      tu_bo_finish(dev, bo);'''
  assert text.count(anchor)==1;text=text.replace(anchor,'''      const uint64_t requested_bytes = bo->size;
      b5q_memory_error("heap-charge", mem_heap_used, mem_heap->size, requested_bytes,
                       ~0ULL, ~0ULL, ~0u, VK_ERROR_OUT_OF_DEVICE_MEMORY);
      tu_bo_finish(dev, bo);''')
  anchor='''   if (mem_heap_used > mem_heap->size) {
      return vk_errorf'''
  assert text.count(anchor)==1;text=text.replace(anchor,'''   if (mem_heap_used > mem_heap->size) {
      b5q_memory_error("heap-precheck", mem_heap_used, mem_heap->size,
                       pAllocateInfo->allocationSize, ~0ULL, ~0ULL,
                       pAllocateInfo->memoryTypeIndex, VK_ERROR_OUT_OF_DEVICE_MEMORY);
      return vk_errorf''')
  anchor='''      result = tu_add_to_heap(device, mem->bo);
      mem->iova = mem->bo->iova;'''
  assert text.count(anchor)==2;text=text.replace(anchor,'''      result = tu_add_to_heap(device, mem->bo);
      /* A rejected charge finishes/invalidates the BO. Never read its slot
       * afterwards: Darwin may already have reused that handle on another thread. */
      if (result == VK_SUCCESS)
         mem->iova = mem->bo->iova;''')
  anchor='''         if (result != VK_SUCCESS) {
            tu_bo_finish(dev, mem->bo);
            mem->bo = NULL;
         }'''
  assert text.count(anchor)==1;text=text.replace(anchor,'''         if (result != VK_SUCCESS) {
            /* tu_add_to_heap already finished the uncharged BO. */
            mem->bo = NULL;
         }''')
 else:
  anchor='''      static unsigned failures;
      const unsigned n = __atomic_add_fetch(&failures, 1u, __ATOMIC_RELAXED);
      if (n <= 16 || !(n & 1023))
         mesa_loge("NativeAdreno import: stage=va-allocate bytes=%llu start=%#llx span=%llu used=%llu holes=%llu count=%u",
            (unsigned long long)size, (unsigned long long)dev->physical_device->va_start,
            (unsigned long long)dev->physical_device->va_size, (unsigned long long)va->used,
            (unsigned long long)va->holes, n);'''
  assert text.count(anchor)==1;text=text.replace(anchor,'''      b5q_memory_error("va-allocate", p_atomic_read(&dev->physical_device->heap.used),
                       dev->physical_device->heap.size, size, va->used, va->holes,
                       ~0u, VK_ERROR_OUT_OF_DEVICE_MEMORY);''')
  text=text.replace('''         mesa_loge("NativeAdreno import: stage=va-free-metadata retaining range");''','''         b5q_memory_error("va-free-metadata", ~0ULL, ~0ULL, size, va->used,
                          va->holes, ~0u, VK_ERROR_OUT_OF_HOST_MEMORY);''')
  text=text.replace('''      return vk_errorf(dev, VK_ERROR_OUT_OF_DEVICE_MEMORY, "BoMap failed: 0x%x", map_error);''','''      b5q_memory_error("bo-map", p_atomic_read(&dev->physical_device->heap.used),
                       dev->physical_device->heap.size, size, ~0ULL, ~0ULL, ~0u, map_error);
      return vk_errorf(dev, VK_ERROR_OUT_OF_DEVICE_MEMORY, "BoMap failed: 0x%x", map_error);''')
  text=text.replace('''         return vk_errorf(dev, VK_ERROR_OUT_OF_DEVICE_MEMORY, "BoAlloc failed: 0x%x", kr);''','''         b5q_memory_error("bo-alloc", p_atomic_read(&dev->physical_device->heap.used),
                          dev->physical_device->heap.size, alloc_size, ~0ULL, ~0ULL, ~0u, kr);
         return vk_errorf(dev, VK_ERROR_OUT_OF_DEVICE_MEMORY, "BoAlloc failed: 0x%x", kr);''')
  anchor='''   if (collected != VK_SUCCESS)
      return vk_errorf(dev, collected, "NativeAdreno import: stage=retired-reap");'''
  assert text.count(anchor)==1;text=text.replace(anchor,'''   if (collected != VK_SUCCESS) {
      b5q_memory_error("retired-reap", p_atomic_read(&dev->physical_device->heap.used),
                       dev->physical_device->heap.size, size, ~0ULL, ~0ULL, ~0u, collected);
      return vk_errorf(dev, collected, "NativeAdreno import: stage=retired-reap");
   }''')
 changes.append((rel,before,text))
a.out.write_text(''.join('diff --git a/'+name+' b/'+name+'\n'+('new file mode 100644\n' if not old else '')+''.join(difflib.unified_diff(old.splitlines(True),new.splitlines(True),fromfile='a/'+name if old else '/dev/null',tofile='b/'+name))for name,old,new in changes))
print('Generated',a.out)
