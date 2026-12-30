enum { UBS_N = 4096, UBS_MAX = UBQ_MAX };
    unsigned h = (unsigned)((addr >> 8) ^ (addr >> 21) ^ (need << 3)) & (UBS_N - 1);
