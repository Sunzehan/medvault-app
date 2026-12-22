"""LLM backends for MedVault.

Two interchangeable backends:
  * OpenAICompatLLM — talks to any OpenAI-compatible /chat/completions endpoint
    (e.g. the on-prem inference server `openai_compat_server.py` on the GPU box,
    or Ollama / vLLM). Default for the HTTP service.
  * LocalHFLLM — loads a cached HuggingFace chat model in-process (standalone
    CLI / selftest on the GPU server).

Both expose the same interface: chat(system, user, max_new_tokens) -> str.
"""
import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request


def _pick_free_gpu():
    """Pick the GPU with the most free memory (shared-server friendly)."""
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=index,memory.used,memory.total",
             "--format=csv,noheader,nounits"], text=True)
        best, best_free = 0, -1
        for line in out.strip().splitlines():
            i, used, total = [int(x) for x in line.split(",")]
            free = total - used
            if free > best_free:
                best, best_free = i, free
        return best
    except Exception:
        return 0


class BaseLLM:
    name = "base"

    def chat(self, system, user, max_new_tokens=220):
        raise NotImplementedError


_RETRYABLE_HTTP = {408, 429, 500, 502, 503, 504}


class OpenAICompatLLM(BaseLLM):
    """Client for an OpenAI-compatible /v1/chat/completions endpoint.

    Transient transport failures (timeouts, connection errors, HTTP 408/429/5xx)
    are retried with bounded exponential backoff; permanent failures and
    malformed responses raise ``RuntimeError`` instead of leaking raw urllib
    errors or hanging indefinitely (every request carries a socket timeout).
    """

    def __init__(self, base_url="http://127.0.0.1:8899/v1", model="medvault-llama3-8b",
                 api_key="medvault-local", timeout=300, retries=2, backoff_s=0.5):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self.retries = max(0, int(retries))
        self.backoff_s = max(0.0, float(backoff_s))
        self.name = f"openai-compat:{model}@{self.base_url}"

    def chat(self, system, user, max_new_tokens=220):
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "temperature": 0.0,
            "max_tokens": max_new_tokens,
            "stream": False,
        }
        body = json.dumps(payload).encode("utf-8")
        attempts = self.retries + 1
        last_error = None
        for attempt in range(attempts):
            req = urllib.request.Request(
                self.base_url + "/chat/completions",
                data=body,
                headers={"Content-Type": "application/json",
                         "Authorization": f"Bearer {self.api_key}"},
                method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    raw = r.read().decode("utf-8")
                data = json.loads(raw)
                choices = data.get("choices") if isinstance(data, dict) else None
                if not isinstance(choices, list) or not choices:
                    raise RuntimeError("LLM response is missing choices")
                message = choices[0].get("message") if isinstance(choices[0], dict) else None
                content = message.get("content") if isinstance(message, dict) else None
                if content is None:
                    raise RuntimeError("LLM response is missing message.content")
                return str(content)
            except urllib.error.HTTPError as exc:
                last_error = exc
                if exc.code not in _RETRYABLE_HTTP or attempt + 1 >= attempts:
                    raise RuntimeError(
                        f"LLM request failed: HTTP {exc.code}") from exc
            except RuntimeError:
                raise
            except (urllib.error.URLError, OSError, ValueError) as exc:
                # URLError covers connection refused/reset/DNS; TimeoutError and
                # socket timeouts are OSError subclasses; ValueError covers
                # malformed JSON or undecodable bytes.
                last_error = exc
                if attempt + 1 >= attempts:
                    raise RuntimeError(
                        f"LLM request failed: {type(exc).__name__}: {exc}") from exc
            if attempt + 1 < attempts and self.backoff_s:
                time.sleep(min(5.0, self.backoff_s * (2 ** attempt)))
        raise RuntimeError(f"LLM request failed: {last_error}")


_HF_FOLDERS = {
    "llama": "models--NousResearch--Meta-Llama-3-8B-Instruct",
    "qwen": "models--Qwen--Qwen2.5-3B-Instruct",
    "qwen3": "models--Qwen--Qwen3-8B",
    "qwen32": "models--Qwen--Qwen3-32B",
}


def _resolve_hf_snapshot(hub, folder):
    """Pick one cached HuggingFace snapshot deterministically.

    Prefers snapshots that contain ``config.json`` and, among them, the most
    recently modified one (ties broken by directory name) instead of reading
    ``os.listdir(...)[0]``, whose order is arbitrary and can pick an incomplete
    or stale revision when several are cached.
    """
    snapdir = os.path.join(hub, folder, "snapshots")
    if not os.path.isdir(snapdir):
        raise FileNotFoundError(
            f"no HuggingFace snapshot cache found for {folder}: {snapdir}")
    entries = [name for name in os.listdir(snapdir)
               if os.path.isdir(os.path.join(snapdir, name))]
    if not entries:
        raise FileNotFoundError(f"empty HuggingFace snapshot cache: {snapdir}")
    with_config = [
        name for name in entries
        if os.path.isfile(os.path.join(snapdir, name, "config.json"))
    ]
    candidates = with_config or entries
    chosen = max(
        candidates,
        key=lambda name: (os.path.getmtime(os.path.join(snapdir, name)), name))
    return os.path.join(snapdir, chosen)


class LocalHFLLM(BaseLLM):
    """In-process HuggingFace chat model loaded lazily from the local HF cache.

    Loading is deferred until the first `chat()` call, so deterministic agent
    tools and the HTTP service can start instantly without a GPU model load.
    """

    def __init__(self, model_key="llama", max_context_tokens=3500):
        os.environ.setdefault("CUDA_DEVICE_ORDER", "PCI_BUS_ID")
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
        self.model_key = model_key
        self.name = f"local-hf:{model_key}"
        self.max_context_tokens = max_context_tokens
        self._loaded = False
        # FastAPI runs sync endpoints in a threadpool; a single HF model must
        # not be loaded twice or called by two generate() calls concurrently.
        self._infer_lock = threading.RLock()

    def _load(self):
        with self._infer_lock:
            if self._loaded:
                return
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer

            folder = _HF_FOLDERS[self.model_key]
            hub = os.path.expanduser("~/.cache/huggingface/hub")
            mp = _resolve_hf_snapshot(hub, folder)
            self.tok = AutoTokenizer.from_pretrained(mp)
            if torch.cuda.is_available():
                dev = os.environ.get("MEDVAULT_GPU") or str(_pick_free_gpu())
                self.model = AutoModelForCausalLM.from_pretrained(
                    mp, torch_dtype=torch.bfloat16, device_map={"": f"cuda:{dev}"})
            else:
                self.model = AutoModelForCausalLM.from_pretrained(mp, torch_dtype=torch.float32)
            self.model.eval()
            self.device = next(self.model.parameters()).device
            if self.tok.pad_token is None:
                self.tok.pad_token = self.tok.eos_token
            self._loaded = True

    def chat(self, system, user, max_new_tokens=220):
        import torch
        with self._infer_lock:
            self._load()
            msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
            try:
                prompt = self.tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True,
                                                      enable_thinking=False)
            except Exception:
                prompt = self.tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
            enc = self.tok([prompt], return_tensors="pt", truncation=True,
                           max_length=self.max_context_tokens).to(self.device)
            with torch.no_grad():
                out = self.model.generate(**enc, max_new_tokens=max_new_tokens, do_sample=False,
                                          pad_token_id=self.tok.eos_token_id)
            return self.tok.decode(out[0][enc["input_ids"].shape[1]:], skip_special_tokens=True)