/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#pragma once
namespace B5qAudioReady {
// Only ENOENT is a Data-mount readiness condition. Do not hide bad firmware,
// permission failures or transport errors behind the retry deadline.
template<class Open,class Sleep>
int open(Open attempt,Sleep sleep,int absent,unsigned &waitedMs) {
    waitedMs=0;
    for(;;) {
        const int error=attempt();
        if(error!=absent||waitedMs==30000)return error;
        sleep(250);waitedMs+=250;
    }
}
}
