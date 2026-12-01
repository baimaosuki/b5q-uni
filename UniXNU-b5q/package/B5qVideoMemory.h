/* SPDX-License-Identifier: GPL-2.0-only */
#pragma once
#include "QcomIrisDevice.h"
#include "B5qMediaDma.h"
bool b5q_video_memory_init(B5qMediaDma::State *);
void b5q_video_pool_log(const char *,uint32_t,uint32_t,uint32_t,uint64_t,uint32_t,int,bool force=false);
bool b5q_video_input(QcomIrisBuffer *,uint64_t);
bool b5q_video_output(QcomIrisBuffer *,uint64_t,uint64_t);
