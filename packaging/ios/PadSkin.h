// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <UIKit/UIKit.h>

static NSString *const G3PadSkinKey=@"G3PadSkin";
static NSString *const G3PadSkinChanged=@"G3PadSkinChanged";

typedef NS_ENUM(uint8_t, G3PadFrame) { G3Classic, G3Ring, G3Bronze, G3Ink };
typedef NS_ENUM(uint8_t, G3PadGlyph) {
    G3Sword, G3Swords, G3Blade, G3Hammer, G3Claws, G3Impact, G3Jump, G3Wings,
    G3Palm, G3Tap, G3Fist, G3Shield, G3Bow, G3Fire, G3Helmet, G3Whip
};
typedef struct {
    __unsafe_unretained NSString *identifier, *name;
    G3PadFrame frame;
    G3PadGlyph light, heavy, jump, interact;
    uint32_t iconRGB, labelRGB;
    BOOL colorFaces;
} G3PadSkin;

// Stable identifiers, never menu positions, go into preferences. Both pickers
// use this catalog. Skins describe artwork only, independent of input/layout.
static const G3PadSkin g3PadSkins[]={
    {@"classic", @"经典键位", G3Classic, 0,0,0,0, 0,0,NO},
    {@"line", @"白线圆键", G3Ring, G3Sword,G3Swords,G3Jump,G3Palm, 0xffffff,0xffffff,NO},
    {@"bronze", @"斯巴达铜盾", G3Bronze, G3Blade,G3Hammer,G3Wings,G3Palm, 0xfff0cc,0xffe7b8,NO},
    {@"ink", @"墨迹彩标", G3Ink, G3Claws,G3Impact,G3Jump,G3Tap, 0xffffff,0xfff3d9,YES},
};
static const NSUInteger g3PadSkinCount=sizeof(g3PadSkins)/sizeof(*g3PadSkins);

static inline const G3PadSkin *g3SavedSkin(void) {
    NSString *name=[NSUserDefaults.standardUserDefaults stringForKey:G3PadSkinKey];
    for (NSUInteger i=0;i<g3PadSkinCount;i++)
        if ([name isEqualToString:g3PadSkins[i].identifier]) return &g3PadSkins[i];
    return &g3PadSkins[2]; // 斯巴达铜盾
}
static inline void g3SaveSkin(const G3PadSkin *skin) {
    [NSUserDefaults.standardUserDefaults setObject:skin->identifier forKey:G3PadSkinKey];
    [NSNotificationCenter.defaultCenter postNotificationName:G3PadSkinChanged object:nil];
}
static inline void g3SkinPicker(UIButton *button, const G3PadSkin *skin, void (^choose)(const G3PadSkin *)) {
    NSMutableArray *items=[NSMutableArray array];
    for (NSUInteger i=0;i<g3PadSkinCount;i++) {
        const G3PadSkin *option=&g3PadSkins[i];
        UIAction *item=[UIAction actionWithTitle:option->name image:nil identifier:nil
            handler:^(UIAction *action){ choose(option); }];
        if (skin==option) item.state=UIMenuElementStateOn;
        [items addObject:item];
    }
    button.showsMenuAsPrimaryAction=YES;
    button.menu=[UIMenu menuWithTitle:@"虚拟按键皮肤" children:items];
    button.accessibilityLabel=@"虚拟按键皮肤";
    button.accessibilityValue=skin->name;
    button.accessibilityIdentifier=G3PadSkinKey;
    [button setTitle:[skin->name stringByAppendingString:@" ▾"] forState:UIControlStateNormal];
}
