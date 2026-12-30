// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stddef.h>
#include <string.h>
/* Only immutable stock archive members, never host paths or save fields. */
static inline const char *g3AirRouteMember(const char *s) {
    if(!s || strncmp(s,"/app0/",6))return NULL;
    const char *member=s+6,*part=member;
    if(strncmp(member,"EXEC/",5) && strncmp(member,"ENGLISH/",8))return NULL;
    for(const char *p=member;;++p) {
        if((size_t)(p-member)>=500)return NULL;
        const unsigned c=(unsigned char)*p;
        if(c=='/' || !c) {
            const size_t n=(size_t)(p-part);
            if(!n || (n==1 && part[0]=='.') || (n==2 && part[0]=='.' && part[1]=='.'))return NULL;
            if(!c)return member;
            part=p+1;
        } else if(!((c>='A' && c<='Z') || (c>='a' && c<='z') || (c>='0' && c<='9')
                    || c=='_' || c=='-' || c=='.'))return NULL;
    }
}
