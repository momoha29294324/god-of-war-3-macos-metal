    dispatch_queue_attr_t feedback_attr = dispatch_queue_attr_make_with_qos_class(DISPATCH_QUEUE_SERIAL, QOS_CLASS_USER_INTERACTIVE, 0);
    static dispatch_queue_t pfq; pfq = dispatch_queue_create("dm.nvn.mtl4-present-feedback", feedback_attr);   // its feedback queue of its own: the present's feedback never waits behind the game's (the descriptor does not hold it)
    MTL4CommandQueueDescriptor *pqd = [MTL4CommandQueueDescriptor new]; pqd.feedbackQueue = pfq;
    NSError *re = nil;
    id<MTL4CommandQueue> pq = [g_dev newMTL4CommandQueueWithDescriptor:pqd error:&re];
    if (!pq) { MLOG("[RED] present: no queue of its own (%s); presents stay on the game's queue", re.localizedDescription.UTF8String); g_present_queue_mode = FRONT_MAC_PQ_OFF; return 0; }
    for (int i = 0; i < 3; i++) {
        if (!(g_pring[i].cb = [g_dev newCommandBuffer])) MDIE("failed to create the present copy's MTL4CommandBuffer[%d]", i);
    }
    if (!(g_pring_ev = [g_dev newSharedEvent]) || !(g_pres_ev = [g_dev newSharedEvent])) MDIE("failed to create the present queue events");
    g_pq4 = pq;
    return 1;
