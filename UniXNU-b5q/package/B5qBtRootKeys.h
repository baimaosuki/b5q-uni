/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#pragma once
#include <stdint.h>
#include <stddef.h>
/* 26C5035r native helper ABI: uint32 type, buffer, uint32 capacity/length,
 * and uint32 *actual for reads. No key bytes are ever logged. */
int b5q_bt_root_read(uint32_t,void *,uint32_t,uint32_t *);
int b5q_bt_root_write(uint32_t,const void *,uint32_t);
void b5q_bt_root_install(intptr_t);
int b5q_bt_bond_read(void *,size_t,size_t *);
int b5q_bt_bond_write(const void *,size_t);
void b5q_bt_bond_install(void);
