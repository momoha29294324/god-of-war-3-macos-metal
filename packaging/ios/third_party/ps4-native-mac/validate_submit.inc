    if (count != 0) {
        if (!dcb_gpu_addrs || !dcb_sizes_in_bytes) {
            return ORBIS_GNM_ERROR_INVALID_VALUE;
        }
        if (ccb_sizes_in_bytes && !ccb_gpu_addrs) {
            return ORBIS_GNM_ERROR_INVALID_VALUE;
        }
    }

    for (uint32_t i = 0; i < count; i++) {
        if (dcb_sizes_in_bytes[i] == 0 || dcb_sizes_in_bytes[i] > 0x3ffffc) {
            return ORBIS_GNM_ERROR_INVALID_VALUE;
        }
        if (ccb_sizes_in_bytes && ccb_sizes_in_bytes[i] > 0x3ffffc) {
            return ORBIS_GNM_ERROR_INVALID_VALUE;
        }
    }
