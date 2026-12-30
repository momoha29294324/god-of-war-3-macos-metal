# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest


TESTS = Path(__file__).resolve().parent


@unittest.skipUnless(sys.platform == "darwin", "Darwin stdio streams")
class MobileRunLog(unittest.TestCase):
    def test_app_installs_one_best_effort_uncaught_exception_handler(self):
        app = (TESTS.parent / "packaging/ios/App.m").read_text()
        handler = app.split("static void g3UncaughtException", 1)[1].split("}", 1)[0]
        main = app.split("int main(", 1)[1]
        self.assertEqual(app.count("NSSetUncaughtExceptionHandler("), 1)
        self.assertEqual(app.count("NSGetUncaughtExceptionHandler("), 1)
        order = [main.index(token) for token in (
            "g3_mobile_log_start(", "g3PreviousExceptionHandler=NSGetUncaughtExceptionHandler()",
            "NSSetUncaughtExceptionHandler(g3UncaughtException)", "UIApplicationMain(")]
        self.assertEqual(order, sorted(order))
        self.assertIn("g3_mobile_log_uncaught_objc();", handler)
        self.assertIn("if (g3PreviousExceptionHandler) g3PreviousExceptionHandler(exception);", handler)
        self.assertNotIn("g3_mobile_log_flush(", handler)
        self.assertNotIn("g3_mobile_log(", handler)
        self.assertIn('@"CFBundleShortVersionString"', main)
        self.assertIn('@"CFBundleVersion"', main)
        self.assertIn('stamp[@"revision"]', main)
        self.assertIn('launch app=%s version=%s build=%s platform=iOS console=%s revision=%s', main)

    def test_app_logs_the_classified_game_report_before_presenting_it(self):
        app = (TESTS.parent / "packaging/ios/App.m").read_text()
        callback = app.split("- (void)reportGameStop:", 1)[1].split("\n}", 1)[0]
        self.assertLess(callback.index("g3_mobile_log_game_alert("), callback.index("[self error:"))
        self.assertIn("alert.reason,alert.shader", callback)
        self.assertEqual(app.count("g3_mobile_log_game_alert("), 1)
        panel = (TESTS.parent / "packaging/ios/ErrorPanel.h").read_text()
        self.assertNotIn("g3_mobile_log_game_alert(", panel)

    def test_first_worker_stop_owns_the_depth_report(self):
        ios = TESTS.parent / "packaging/ios"
        boot = (ios / "Bootstrap.c").read_text()
        block = boot[boot.index("void gow3_ios_post_packet_stop("):
                     boot.index("_Noreturn void gow3_ios_stop(")]
        checkpoint = boot[boot.index("void gow3_ios_checkpoint(void)"):
                          boot.index("int gow3_ios_video_active(void)")]
        self.assertLess(checkpoint.index("report->indexedDepthReceipt=worker_indexed_depth_receipt"),
                        checkpoint.index("gow3_ios_missing(worker_stop)"))
        fixture = r"""
#include <assert.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
#include "RenderDiagnostic.h"
static _Atomic int worker_state;
static char worker_stop[128];
static uint64_t worker_indexed_depth_receipt;
static pthread_mutex_t m=PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t cv=PTHREAD_COND_INITIALIZER;
static int phase;
static void gow3_ios_checkpoint(void) {}
static void gow3_ios_cancel_event_waits(void (*checkpoint)(void)) { (void)checkpoint; }
#define TARGET_OS_IOS 0
""" + block + r"""
static const G3GnmStop pm4={.site=G3_GNM_PACKET,.hasPacket=true,.opcode=0x27,.packetWord=150420};
static G3DepthAttachmentInfo depth={{960,540,2,260},{960,540,1,80},960,540,G3DepthOwnerValid,
                                    {960,540,1,260},G3DepthBasesDifferent,1,true,false};
static void stage(uint64_t job) {
    g3_render_depth_begin_job(job);
    g3_render_depth_attachment_failure(G3DepthAttachmentSampleCount,1,2,828,&depth);
}
static void *lose(void *unused) {
    (void)unused;
    stage(3123);
    pthread_mutex_lock(&m);
    phase=1; pthread_cond_broadcast(&cv);
    while(phase<2) pthread_cond_wait(&cv,&m);
    pthread_mutex_unlock(&m);
    gow3_ios_post_packet_stop("Metal 4 indexed triangles",3123,&pm4);
    return NULL;
}
int main(void) {
    pthread_t t;
    char out[512];
    g3_render_shader_reset();
    assert(!pthread_create(&t,NULL,lose,NULL));
    pthread_mutex_lock(&m);
    while(phase<1) pthread_cond_wait(&cv,&m);
    gow3_ios_post_stop("Metal 4 scanout copy failed");
    phase=2; pthread_cond_broadcast(&cv);
    pthread_mutex_unlock(&m);
    assert(!pthread_join(t,NULL));
    assert(!strcmp(worker_stop,"Metal 4 scanout copy failed"));
    assert(!worker_indexed_depth_receipt);
    g3_render_stop_report(out,sizeof(out),0);
    assert(!out[0]);

    g3_render_shader_reset();
    atomic_store(&worker_state,0);
    stage(3123);
    g3_render_depth_begin_job(3124);  // another indexed error must not inherit that packet
    gow3_ios_post_packet_stop("Metal 4 indexed triangles",3124,&pm4);
    assert(!worker_indexed_depth_receipt);
    assert(atomic_load(&worker_state)==2);

    g3_render_shader_reset();
    atomic_store(&worker_state,0);
    stage(3123);
    gow3_ios_post_packet_stop("Metal 4 indexed triangles",3123,&pm4);
    uint64_t receipt=worker_indexed_depth_receipt;
    assert(receipt);
    gow3_ios_post_stop("Metal 4 scanout copy failed");
    assert(worker_indexed_depth_receipt==receipt);
    g3_render_stop_report(out,sizeof(out),receipt);
    assert(strstr(out,"indexed-depth: reason=color-depth-samples"));
    g3_render_shader_reset();
    g3_render_stop_report(out,sizeof(out),receipt); assert(!out[0]);
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/"stop.c"
            binary=Path(tmp)/"stop"
            source.write_text(fixture)
            subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-I", ios,
                            source, ios/"RenderDiagnostic.c", "-o", binary], check=True)
            subprocess.run([binary], check=True, timeout=10)

    def test_crash_frames_only_include_attributed_image_offsets(self):
        with tempfile.TemporaryDirectory() as tmp:
            ios = TESTS.parent / "packaging/ios"
            binary = Path(tmp) / "crash"
            subprocess.run(["cc", "-DG3_MOBILE_TEST", "-fobjc-arc", "-Wall", "-Wextra", "-Werror",
                            "-I", ios, TESTS / "ios_crash_diagnostic.m", ios / "MobileLog.c",
                            "-framework", "Foundation", "-o", binary], check=True)
            subprocess.run([binary, tmp], check=True)
            frames = (Path(tmp) / "log.txt").read_text().splitlines()
            self.assertEqual([line.split(" ", 1)[1] for line in frames], [
                "crash-frame index=0 image=MetalFX offset=0x10 uuid=-",
                "crash-frame index=2 image=GOW3 offset=0x2a uuid=12345678-1111-2222-3333-1234567890AB",
            ])

    def test_console_order_privacy_hang_fatal_and_rotation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ios = TESTS.parent / "packaging/ios"
            binary = root / "console"
            subprocess.run(["cc", "-std=gnu11", "-DG3_MOBILE_TEST", "-Wall", "-Wextra", "-Werror",
                            "-I", ios, TESTS / "ios_mobile_log.c", ios / "MobileLog.c", ios / "RenderDiagnostic.c", "-o", binary], check=True)
            docs = root / "Documents"
            docs.mkdir()
            active = docs / "log.txt"
            previous = docs / "log.prev.txt"
            def read_during_launch():
                # Rotation renames the old segment before opening the new one.
                try:
                    return active.read_text()
                except FileNotFoundError:
                    return ""

            active.write_text("old session\n")
            started = subprocess.run([binary, docs, "startup"], capture_output=True, timeout=10)
            self.assertEqual(started.returncode, 0, started.stderr)
            self.assertIn(b"system-crash-channel\n", started.stderr)
            first = active.read_text()
            self.assertEqual(first.count("fatal-objc-uncaught see-system-crash-report"), 1)
            self.assertEqual(previous.read_text(), "old session\n")
            ordered = ("launch fixture", "stdout video-out targets=3 width=1280 height=720",
                       "stderr gnm-unsupported opcode=0x50 packetOffset=16", "guest-stop reason=GNM WAIT_REG_MEM",
                       "boot complete")
            self.assertEqual(sorted(first.index(part) for part in ordered), [first.index(part) for part in ordered])
            self.assertEqual(first.count("gnm-invalid-command-count"), 16)
            self.assertEqual(first.count("gnm-worker-stop reason="), 1)
            self.assertIn("gnm-worker-stop reason=unclassified", first)
            self.assertIn("guest-unresolved-import slot=72", first)
            self.assertIn("guest-module-start module=2 nativeBindings=17", first)
            self.assertNotIn("12345", first)
            for sensitive in ("/private", "secret", "not-for-log", "GNM submit"):
                self.assertNotIn(sensitive, first)
            with subprocess.Popen([binary, docs, "blocked"]) as blocked:
                try:
                    expiry = time.monotonic() + 3
                    while time.monotonic() < expiry and "gpu-drain waiting" not in read_during_launch():
                        time.sleep(0.01)
                    live = active.read_text()
                    self.assertIn("gnm-worker-stop reason=GNM WAIT_REG_MEM", live)
                    self.assertIn("gpu-drain waiting", live)
                    self.assertEqual(previous.read_text(), first)
                finally:
                    blocked.terminate()
            with subprocess.Popen([binary, docs, "indexed-alert"]) as blocked:
                try:
                    expiry = time.monotonic() + 3
                    alert = "game-alert stage=game-runtime reason=Metal 4 indexed triangles recoverable=0"
                    expected = [
                        alert,
                        "fragment: 3ea8243dc299f63d (layout-rejected)",
                        "indexed-bind: variant=0 op=texture-type binding=4 expected=3 actual=2",
                        "location=Geometry.inc:404 stage=fragment vs=3ea8243d8634f5c0 ps=3ea8243dc299f63d",
                    ]
                    while time.monotonic() < expiry:
                        alert_log = read_during_launch()
                        rows = [line for line in alert_log.splitlines() if "game-alert " in line]
                        if rows:
                            break
                        time.sleep(0.01)
                    self.assertEqual(len(rows), 1, alert_log)
                    self.assertIsNone(blocked.poll())
                    for part in expected:
                        self.assertIn(part, rows[0])
                    self.assertLess(alert_log.index("guest-stop reason=Metal 4 indexed triangles"),
                                    alert_log.index(alert))
                    self.assertNotIn("/private/", alert_log)
                finally:
                    blocked.terminate()
            with subprocess.Popen([binary, docs, "indexed-depth-alert"]) as blocked:
                try:
                    deadline = time.monotonic() + 3
                    detail = "indexed-depth: reason=color-depth-samples guestDraw=960x540"
                    depth_alert_log = ""
                    while time.monotonic() < deadline:
                        depth_alert_log = read_during_launch()
                        if detail in depth_alert_log:
                            break
                        time.sleep(0.01)
                    self.assertIsNone(blocked.poll())
                    self.assertIn(detail, depth_alert_log)
                    self.assertIn("depth=960x540/2x format=260 color=960x540/1x format=80 owner=valid", depth_alert_log)
                    self.assertNotIn("/private/", depth_alert_log)
                    self.assertEqual(previous.read_text(), alert_log)
                finally:
                    blocked.terminate()
            unknown = subprocess.run([binary, docs, "unknown-alert"], capture_output=True, timeout=10)
            self.assertEqual(unknown.returncode, 0, unknown.stderr)
            unknown_log = active.read_text()
            self.assertIn("game-alert stage=game-runtime reason=Metal 4 fullscreen pass recoverable=1", unknown_log)
            self.assertIn("layout-rejected; reflection-layout-rejected", unknown_log)
            self.assertIn("fragment: 00000000000000ff (unclassified)", unknown_log)
            self.assertIn("game-alert stage=game-runtime reason=unclassified recoverable=0", unknown_log)
            self.assertIn("reason=Metal 4 dual color pass recoverable=0 detail=dual-color: stage=source-owner "
                          "draw=1564x720 pitch=1664 sourceSamples=1 owner=invalidated", unknown_log)
            self.assertIn("detail=indexed-color: target=primary owner=invalidated cause=writeback "
                          "guestDraw=1564x720 guestSamples=1", unknown_log)
            self.assertIn("detail=indexed: stage=surface-owner location=Geometry.inc:1053 "
                          "guestDraw=1564x720 guestSamples=2 indices=1200 surfaces=42 hostSamples=1 "
                          "logicalTarget=1564x720 metalTexture=1172x540/1x owner=invalidated cause=writeback "
                          "vs=8cc3878b10b611ad ps=8cc3878b48737082 scene=1172x540 msaa=1x job=97842 packetWord=214295 opcode=0x27",
                          unknown_log)
            self.assertIn("detail=indexed: stage=replay-begin location=Screen.m:2359", unknown_log)
            self.assertNotIn("/private/", unknown_log)
            self.assertEqual(previous.read_text(), depth_alert_log)
            failed = subprocess.run([binary, docs, "fatal"], capture_output=True, timeout=10)
            self.assertEqual(failed.returncode, -signal.SIGABRT, failed.stderr)
            last = active.read_text()
            self.assertEqual(previous.read_text(), unknown_log)
            self.assertIn("guest-debug-exception code=0x5", last)
            self.assertIn("gnm-worker-stop reason=GNM SET_PREDICATION", last)
            self.assertIn("host-fatal fixture", last)
            self.assertNotIn("eebbee", last)
            self.assertEqual(last.count("fatal-signal SIGABRT"), 1)
            subprocess.run([binary, docs, "startup"], check=True, capture_output=True, timeout=10)
            self.assertEqual(previous.read_text(), last)
            self.assertIn("previous-fatal-signal SIGABRT", active.read_text())
            subprocess.run([binary, docs, "startup"], check=True, capture_output=True, timeout=10)
            self.assertNotIn("previous-fatal-signal", active.read_text())
            worker = subprocess.run([binary, docs, "worker-fault"], capture_output=True, timeout=10)
            self.assertIn(worker.returncode, (-signal.SIGTRAP, -signal.SIGILL))
            self.assertNotIn("sample-before-worker-fault", previous.read_text())
            crashed = active.read_text()
            self.assertGreater(len(crashed), 256*1024)
            self.assertIn("launch fixture version=1.2.3 build=42 revision=abcdef0", crashed)
            self.assertEqual(crashed.count("sample-before-worker-fault"), 6000)
            self.assertIn("fatal-signal " + signal.Signals(-worker.returncode).name, crashed)
            subprocess.run([binary, docs, "startup"], check=True, capture_output=True, timeout=10)
            self.assertEqual(previous.read_text(), crashed)
            self.assertIn("previous-fatal-signal", active.read_text())
