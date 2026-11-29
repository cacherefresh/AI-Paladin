"""
Hardware probe and model fit.

Run from ai-paladin/:  python3 -m unittest tests.test_hwprobe_fit -v

The probe is tested against saved outputs, never against the machine the
tests run on.
"""

import os
import sys
import tempfile
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
os.environ.setdefault("AI_PALADIN_LOG_DIR",
                      tempfile.mkdtemp(prefix="ai-paladin-test-"))

import yaml                                                  # noqa: E402

from ai_paladin import paths                                 # noqa: E402
from ai_paladin.router import fit                            # noqa: E402
from ai_paladin.server import hwprobe                        # noqa: E402

GIB = 1024 ** 3

CPUINFO = "\n\n".join(
    "processor\t: %d\nmodel name\t: Test CPU 9000\nphysical id\t: 0\n"
    "core id\t\t: %d" % (i, i // 2) for i in range(8))
MEMINFO = "MemTotal:       33554432 kB\nMemAvailable:   25165824 kB\n"


class FakeSystem(hwprobe.System):
    def __init__(self, files=None, dirs=None, tools=None, outputs=None,
                 exists=None, free=500 * GIB, threads=8):
        self.files = files or {}
        self.dirs = dirs or {}
        self.tools = tools or {}
        self.outputs = outputs or {}
        self._exists = set(exists or [])
        self.free = free
        self.threads = threads

    def read(self, path):
        return self.files.get(path)

    def listdir(self, path):
        return self.dirs.get(path, [])

    def exists(self, path):
        return path in self._exists or path in self.files

    def which(self, name):
        return self.tools.get(name)

    def run(self, argv, timeout=4.0):
        return self.outputs.get(argv[0])

    def disk_free(self, path):
        return self.free

    def affinity(self):
        return self.threads

    def home(self):
        return "/home/tester"


def amd_card(card, device_id, vram, gtt=0):
    base = "/sys/class/drm/%s/device" % card
    return {base + "/vendor": "0x1002\n", base + "/device": device_id + "\n",
            base + "/mem_info_vram_total": "%d\n" % vram,
            base + "/mem_info_vram_used": "%d\n" % (vram // 10),
            base + "/mem_info_gtt_total": "%d\n" % gtt}


BASE_FILES = {"/proc/cpuinfo": CPUINFO, "/proc/meminfo": MEMINFO}


class ProbeTests(unittest.TestCase):

    def test_cpu_and_ram_are_detected(self):
        hw = hwprobe.probe(FakeSystem(files=BASE_FILES))
        self.assertEqual(hw["cpu"]["threads"], 8)
        self.assertEqual(hw["cpu"]["cores"], 4)
        self.assertEqual(hw["cpu"]["source"], "detected")
        self.assertEqual(hw["ram"]["total_gb"], 32.0)
        self.assertEqual(hw["ram"]["available_gb"], 24.0)

    def test_unreadable_proc_is_marked_assumed_not_guessed(self):
        hw = hwprobe.probe(FakeSystem())
        self.assertEqual(hw["ram"]["source"], "assumed")
        self.assertIsNone(hw["ram"]["total_gb"])
        self.assertEqual(hw["cpu"]["source"], "assumed")

    def test_cpu_only(self):
        hw = hwprobe.probe(FakeSystem(files=BASE_FILES))
        self.assertEqual(hw["gpus"], [])
        self.assertEqual(hw["usable_vram_gb"], 0.0)

    def test_nvidia_two_gpus_plans_on_the_larger(self):
        sys_ = FakeSystem(files=BASE_FILES,
                          tools={"nvidia-smi": "/usr/bin/nvidia-smi"},
                          outputs={"nvidia-smi":
                                   "NVIDIA GeForce RTX 4090, 24564, 512\n"
                                   "NVIDIA GeForce RTX 3060, 12288, 100\n"})
        hw = hwprobe.probe(sys_)
        self.assertEqual(len(hw["gpus"]), 2)
        self.assertEqual(hw["gpus"][0]["vram_total_gb"], 24.0)
        self.assertEqual(hw["usable_vram_gb"], 24.0)

    def test_nvidia_smi_present_but_driver_broken(self):
        sys_ = FakeSystem(files=BASE_FILES,
                          tools={"nvidia-smi": "/usr/bin/nvidia-smi"})
        hw = hwprobe.probe(sys_)
        self.assertEqual(hw["gpus"][0]["source"], "assumed")
        self.assertIsNone(hw["gpus"][0]["vram_total_gb"])
        self.assertEqual(hw["usable_vram_gb"], 0.0)

    def test_amd_discrete_and_integrated(self):
        files = dict(BASE_FILES)
        files.update(amd_card("card1", "0x7480", 8 * GIB))
        files.update(amd_card("card2", "0x150e", 2 * GIB, gtt=46 * GIB))
        sys_ = FakeSystem(files=files, dirs={
            "/sys/class/drm": ["card1", "card1-DP-1", "card2"]})
        hw = hwprobe.probe(sys_)
        kinds = {g["card"]: g["kind"] for g in hw["gpus"]}
        self.assertEqual(kinds, {"card1": "discrete", "card2": "integrated"})
        integrated = [g for g in hw["gpus"] if g["kind"] == "integrated"][0]
        self.assertEqual(integrated["source"], "assumed")
        self.assertEqual(hw["usable_vram_gb"], 8.0)   # the iGPU is not counted

    def test_npu_is_reported_and_never_counted(self):
        sys_ = FakeSystem(files=BASE_FILES, dirs={"/dev/accel": ["accel0"]})
        hw = hwprobe.probe(sys_)
        self.assertTrue(hw["npu"]["present"])
        self.assertEqual(hw["usable_vram_gb"], 0.0)

    def test_ollama_not_installed(self):
        hw = hwprobe.probe(FakeSystem(files=BASE_FILES))
        self.assertEqual(hw["ollama"]["mode"], "none")
        self.assertIn("ai-paladin setup",
                      "\n".join(hwprobe.summary_lines(hw)))

    def test_ollama_system_service_and_its_settings(self):
        sys_ = FakeSystem(
            files=BASE_FILES, tools={"ollama": "/usr/local/bin/ollama"},
            outputs={"systemctl":
                     "Environment=PATH=/usr/bin OLLAMA_KV_CACHE_TYPE=q8_0 "
                     "OLLAMA_FLASH_ATTENTION=1\nLoadState=loaded\n"
                     "ActiveState=active\n"})
        o = hwprobe.probe(sys_)["ollama"]
        self.assertEqual(o["mode"], "system-service")
        self.assertTrue(o["needs_sudo_to_configure"])
        self.assertEqual(o["service_env"]["OLLAMA_KV_CACHE_TYPE"], "q8_0")
        self.assertNotIn("PATH", o["service_env"])

    def test_ollama_user_level_copy_from_setup(self):
        binary = "/home/tester/.local/share/ai-paladin/ollama/bin/ollama"
        env = os.environ.pop("XDG_DATA_HOME", None)
        try:
            o = hwprobe.probe(FakeSystem(files=BASE_FILES,
                                         exists=[binary]))["ollama"]
        finally:
            if env is not None:
                os.environ["XDG_DATA_HOME"] = env
        self.assertEqual(o["mode"], "managed")
        self.assertEqual(o["binary"], binary)
        self.assertFalse(o["needs_sudo_to_configure"])


HW_CPU = {"ram": {"total_gb": 32.0}, "usable_vram_gb": 0.0}
HW_GPU = {"ram": {"total_gb": 32.0}, "usable_vram_gb": 24.0}
M20 = {"id": "m20", "weights_gb": 13.8, "params_b": 21, "active_b": 3.6,
       "roles": ["engineer"], "labels": ["coding"],
       "kv_bytes_per_token": 100_000}


class FitTests(unittest.TestCase):

    def test_need_is_weights_plus_cache_plus_overhead(self):
        n = fit.need(M20, ctx=8000)
        self.assertEqual(n["kv_gb"], 0.8)
        self.assertAlmostEqual(n["total_gb"], 13.8 + 0.8 + fit.OVERHEAD_GB)

    def test_tiers(self):
        t = lambda gb, ram, vram, gpu: fit.tier(gb, ram, vram, gpu)["id"]
        self.assertEqual(t(10, 32, 24, True), "green")
        self.assertEqual(t(20, 32, 24, True), "blue")
        self.assertEqual(t(30, 32, 24, True), "amber")
        self.assertEqual(t(50, 32, 24, True), "orange")   # spills 26 of 32 GB
        self.assertEqual(t(10, 32, 0, True), "purple")
        self.assertEqual(t(20, 32, 0, True), "orange")
        self.assertEqual(t(40, 32, 0, True), "red")
        self.assertEqual(t(60, 32, 24, True), "red")

    def test_gpu_switch_off_ignores_vram(self):
        self.assertEqual(fit.tier(10, 32, 24, False)["id"], "purple")

    def test_every_tier_has_a_text_label(self):
        for t in fit.TIERS.values():
            self.assertTrue(t["label"])

    def test_cache_types_and_turboquant_is_estimate_only(self):
        s = fit.kv_savings(M20, ctx=10000)
        rows = {r["type"]: r for r in s["rows"]}
        self.assertEqual(rows["f16"]["saved_gb"], 0)
        self.assertAlmostEqual(rows["q8_0"]["saved_pct"], 46.9, places=1)
        self.assertAlmostEqual(rows["q4_0"]["saved_pct"], 71.9, places=1)
        self.assertTrue(rows["q8_0"]["runs_here"])
        self.assertFalse(rows["turbo3"]["runs_here"])

    def test_unknown_dimensions_are_marked_assumed(self):
        m = {"id": "x", "weights_gb": 5, "params_b": 7}
        self.assertEqual(fit.need(m)["kv_source"], "assumed")
        self.assertEqual(fit.kv_savings(m)["rows"][1]["basis"], "assumed")

    def test_embedding_model_has_no_cache(self):
        m = {"id": "e", "weights_gb": 0.05, "capabilities": ["embed"]}
        self.assertEqual(fit.need(m, ctx=8192)["kv_gb"], 0)
        self.assertIsNone(fit.speed(m, "cpu")["tok_s"])

    def test_kv_from_model_info(self):
        info = {"general.architecture": "llama", "llama.block_count": 24,
                "llama.attention.head_count": 16,
                "llama.attention.head_count_kv": 8,
                "llama.embedding_length": 2048}
        # 24 layers x 8 kv heads x (128 + 128) x 2 bytes
        self.assertEqual(fit.kv_from_model_info(info), 24 * 8 * 256 * 2)
        self.assertIsNone(fit.kv_from_model_info({"general.architecture": "x"}))

    def test_speed_is_labelled_an_estimate(self):
        s = fit.speed(M20, "cpu")
        self.assertIn("estimate", s["basis"])
        self.assertIn("assumed", s["basis"])
        self.assertIn("measured", fit.speed(M20, "cpu", bandwidth=75)["basis"])

    def test_budget_refuses_and_context_shrinks_to_fit(self):
        a = fit.assess(M20, HW_CPU, gpu_on=False, ctx=8192, budget_gb=12)
        self.assertTrue(a["over_budget"])
        self.assertFalse(a["fits"])
        self.assertEqual(fit.ctx_for_budget(M20, 15.3, want_ctx=8192), 4096)
        self.assertIsNone(fit.ctx_for_budget(M20, 12, want_ctx=8192))

    def test_recommend_takes_the_first_comfortable_entry_in_catalog_order(self):
        big = {"id": "big", "weights_gb": 28, "roles": ["engineer"],
               "labels": ["coding"], "kv_bytes_per_token": 1}
        rec = fit.recommend([big, M20], "engineer", HW_CPU, gpu_on=False)
        self.assertEqual(rec["model"]["id"], "m20")       # big is "heavy"
        rec = fit.recommend([big], "engineer", HW_CPU, gpu_on=False)
        self.assertEqual(rec["model"]["id"], "big")       # nothing better
        self.assertIsNone(fit.recommend([big], "clerk", HW_CPU, False))

    def test_recommend_honours_the_callers_rules(self):
        deny = lambda m: (m["id"] != "m20", "not allowed")
        self.assertIsNone(fit.recommend([M20], "engineer", HW_GPU, True,
                                        allowed=deny))


class CatalogTests(unittest.TestCase):

    def setUp(self):
        with open(paths.shipped("models", "catalog.yaml"), encoding="utf-8") as fh:
            self.cat = yaml.safe_load(fh)

    def test_every_entry_states_roles_origin_and_size(self):
        for m in self.cat["models"]:
            self.assertTrue(m.get("roles"), m["id"])
            self.assertTrue(set(m["roles"]) <= {"sentry", "clerk", "engineer"})
            self.assertTrue(m.get("origin"), m["id"])
            self.assertTrue(m.get("weights_gb"), m["id"])

    def test_every_local_bot_has_a_us_model_with_an_allowed_licence(self):
        allow = set(self.cat["license_allowlist"])
        for role in ("sentry", "clerk", "engineer"):
            ok = [m for m in self.cat["models"]
                  if role in m["roles"] and m["origin"] == "US"
                  and m["license"] in allow]
            self.assertTrue(ok, "no US model for the %s" % role)

    def test_sentry_models_are_embedding_models(self):
        for m in self.cat["models"]:
            if "sentry" in m["roles"]:
                self.assertIn("embed", m["capabilities"], m["id"])


if __name__ == "__main__":
    unittest.main()
