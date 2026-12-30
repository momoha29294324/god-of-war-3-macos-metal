// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <UIKit/UIKit.h>
#import "ColorMenu.h"
#import "MobileQualitySettings.h"

static inline UIMenu *g3MobileColorMenu(unsigned i,unsigned selected,void (^changed)(void)) {
    NSMutableArray<UIAction *> *options=[NSMutableArray array];
    for (unsigned n=g3ColorOptions[i].min;n<=g3ColorOptions[i].max;n+=g3ColorOptions[i].step) {
        UIAction *item=[UIAction actionWithTitle:g3ColorLabel(i,n) image:nil identifier:nil handler:^(UIAction *action) {
            [NSUserDefaults.standardUserDefaults setInteger:n forKey:@(g3ColorOptions[i].key)];
            changed();
        }];
        if (selected==n) item.state=UIMenuElementStateOn;
        [options addObject:item];
    }
    return [UIMenu menuWithTitle:g3ColorNames[i] children:options];
}
