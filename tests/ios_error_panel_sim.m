// SPDX-License-Identifier: GPL-2.0-or-later
// Standalone UIKit integration fixture; never linked into the game.
#import "ErrorPanel.h"
#define MUST(x) do { if(!(x)){ NSLog(@"FAIL line %d",__LINE__); abort(); } } while(0)
static NSString *const reportFixture=@"GOW3 iOS · Build 13\n阶段：游戏运行\n原因：Metal 4 indexed triangles\nfragment: 3ea8243dc299f63d (layout-rejected)\nindexed-bind: variant=0 op=texture-type binding=4 expected=3 actual=2 location=Geometry.inc:404";
static NSString *const logFixture=@"launch build=28\ngnm-stop site=packet job=2094\ngame-alert stage=game-runtime reason=Metal 4 indexed triangles\n";
static void later(double dt,dispatch_block_t b){dispatch_after(dispatch_time(DISPATCH_TIME_NOW,(int64_t)(dt*NSEC_PER_SEC)),dispatch_get_main_queue(),b);}
// A cold share service may take several seconds to attach its view.
static void whenShareVisible(G3IssuePresenter *presenter, unsigned attempts, dispatch_block_t check) {
    UIActivityViewController *sheet=[presenter valueForKey:@"shareSheet"];
    if (sheet.viewIfLoaded.window) { check(); return; }
    MUST(attempts>0);
    later(0.1,^{ whenShareVisible(presenter,attempts-1,check); });
}
@interface FixtureScene:UIResponder<UIWindowSceneDelegate>
@property(nonatomic,strong) UIWindow *window;
@property(nonatomic,strong) G3IssuePresenter *presenter;
@end
@implementation FixtureScene
- (void)scene:(UIScene *)scene willConnectToSession:(UISceneSession *)session options:(UISceneConnectionOptions *)options {
    self.window=[[UIWindow alloc] initWithWindowScene:(UIWindowScene *)scene];
    UIViewController *root=[UIViewController new]; self.window.rootViewController=root;
    self.presenter=[G3IssuePresenter new]; self.presenter.owner=root; [self.window makeKeyAndVisible];
    // Offered before the scene is active: no attempt to present yet.
    G3Issue *issue=[G3Issue stopped:reportFixture];
    issue.runtimeTitle=@"游戏已停止，绘制三角形失败";
    [self.presenter offer:issue];
    MUST(!root.presentedViewController);
}
- (void)sceneDidBecomeActive:(UIScene *)scene {
    static BOOL once; if(once)return; once=YES;
    UIViewController *root=self.window.rootViewController,*cover=[UIViewController new];
    G3IssuePresenter *p=self.presenter;
    [root presentViewController:cover animated:NO completion:^{
        [p pump]; MUST(root.presentedViewController==cover);
        [cover dismissViewControllerAnimated:NO completion:nil];
        later(1,^{
            G3StopPanel *panel=[p valueForKey:@"stopPanel"];
            G3Issue *issue=[p valueForKey:@"shown"];
            MUST(panel.window && !root.presentedViewController);
            MUST([panel.summary.text isEqual:issue.runtimeTitle] && [issue.text isEqual:reportFixture]);
            MUST(panel.closeButton && panel.exportButton && panel.reportCopyButton);
            [p offer:[G3Issue stopped:issue.text]];
            MUST(panel==[p valueForKey:@"stopPanel"]);
            [panel.reportCopyButton sendActionsForControlEvents:UIControlEventTouchUpInside];
            MUST([UIPasteboard.generalPasteboard.string isEqual:issue.text]);
            G3StopPanel *copy=[p valueForKey:@"stopPanel"];
            MUST(!panel.window && copy.window && !root.presentedViewController);
            MUST([copy.summary.text containsString:@"已复制错误"]);
            MUST([copy.exportButton.currentTitle isEqual:@"导出日志"]);
            NSURL *log=[NSFileManager.defaultManager URLsForDirectory:NSDocumentDirectory inDomains:NSUserDomainMask].firstObject;
            log=[log URLByAppendingPathComponent:@"log.txt"];
            MUST([logFixture writeToURL:log atomically:YES encoding:NSUTF8StringEncoding error:NULL]);
            [copy.exportButton sendActionsForControlEvents:UIControlEventTouchUpInside];
            MUST(!copy.window);
            whenShareVisible(p,300,^{
                UIActivityViewController *sheet=[p valueForKey:@"shareSheet"];
                MUST([sheet isKindOfClass:UIActivityViewController.class] && sheet.viewIfLoaded.window);
                NSFileManager *files=NSFileManager.defaultManager;
                NSURL *cache=[files URLsForDirectory:NSCachesDirectory inDomains:NSUserDomainMask].firstObject;
                NSURL *exports=[cache URLByAppendingPathComponent:@"LogExports"];
                NSArray<NSURL *> *dirs=[files contentsOfDirectoryAtURL:exports includingPropertiesForKeys:nil options:0 error:NULL];
                MUST(dirs.count==1);
                NSURL *found=[dirs.firstObject URLByAppendingPathComponent:@"log.txt"];
                MUST([[NSString stringWithContentsOfURL:found encoding:NSUTF8StringEncoding error:NULL] isEqual:logFixture]);
                MUST([@"new session" writeToURL:log atomically:YES encoding:NSUTF8StringEncoding error:NULL]);
                MUST([[NSString stringWithContentsOfURL:found encoding:NSUTF8StringEncoding error:NULL] isEqual:logFixture]);
                // Simulate cancellation without sending anything to a share destination.
                UIActivityViewControllerCompletionWithItemsHandler finish=sheet.completionWithItemsHandler;
                MUST(finish);
                sheet.completionWithItemsHandler=nil;
                [sheet dismissViewControllerAnimated:NO completion:^{
                    finish(nil,NO,nil,nil);
                    MUST(![files fileExistsAtPath:found.path]);
                    MUST([[NSString stringWithContentsOfURL:log encoding:NSUTF8StringEncoding error:NULL] isEqual:@"new session"]);
                    later(1,^{
                        G3StopPanel *restored=[p valueForKey:@"stopPanel"];
                        MUST(restored.window && [restored.summary.text isEqual:issue.runtimeTitle]);
                        MUST([files removeItemAtURL:log error:NULL]);
                        [restored.exportButton sendActionsForControlEvents:UIControlEventTouchUpInside];
                        later(1,^{
                            G3StopPanel *missing=[p valueForKey:@"stopPanel"];
                            MUST(missing.window && [missing.summary.text containsString:@"暂无日志可导出"]);
                            MUST(!root.presentedViewController);
                            NSString *path=[NSHomeDirectory() stringByAppendingPathComponent:@"Documents/ui-result.txt"];
                            MUST([@"PASS runtime panel log share" writeToFile:path atomically:YES encoding:NSUTF8StringEncoding error:NULL]);
                        });
                    });
                }];
            });
        });
    }];
}
@end
@interface FixtureApp:UIResponder<UIApplicationDelegate>
@end
@implementation FixtureApp
- (UISceneConfiguration *)application:(UIApplication *)app configurationForConnectingSceneSession:(UISceneSession *)s options:(UISceneConnectionOptions *)o {
    UISceneConfiguration *c=[[UISceneConfiguration alloc] initWithName:nil sessionRole:s.role]; c.delegateClass=FixtureScene.class; return c;
}
@end
int main(int argc,char **argv){@autoreleasepool{return UIApplicationMain(argc,argv,nil,NSStringFromClass(FixtureApp.class));}}
