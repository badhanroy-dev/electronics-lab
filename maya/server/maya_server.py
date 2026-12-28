#!/usr/bin/env python3
"""Maya's AI server for your PC: hearing, thinking and speaking, all without the internet.

  python maya_server.py                        English
  python maya_server.py --model qwen3.5:4b     quicker, but less clever
  python maya_server.py --language bn --stt small    Bangla
  python maya_server.py --token SECRET         only for robots that know the token

Thinking (and looking at pictures) is done by Ollama on this PC. Hearing (Whisper) and the
voice (VITS) run inside this program with sherpa-onnx. The first start downloads the models.
The addresses are the same as OpenAI's: /v1/chat/completions, /v1/audio/transcriptions,
/v1/audio/speech and /v1/models.
"""
import argparse
import email.parser
import email.policy
import hmac
import http.client
import io
import json
import os
import re
import shutil
import socket
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.request
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
MODELS = os.path.join(HERE, "models")
DOWNLOADS = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
ENGLISH_VOICE = "vits-piper-en_US-hfc_female-medium"
BANGLA_VOICE = "vits-coqui-bn-custom_female"
BANGLA = re.compile("[\u0980-\u09FF]")
LARGEST_BODY = 30_000_000                  # bytes
BEACON_PORT = 8101                         # where Maya listens for this server
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Problem(Exception):
    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


# ---------------------------------------------------------------- models
def model_folder(group, name):
    """The folder of a model. Download it the first time."""
    folder = os.path.join(MODELS, name)
    if os.path.isdir(folder):
        return folder
    os.makedirs(MODELS, exist_ok=True)
    packed, unpacked = folder + ".download", folder + ".unpacking"
    url = f"{DOWNLOADS}{group}/{name}.tar.bz2"
    print(f"Downloading {name} (only once)")
    try:
        with urllib.request.urlopen(url, timeout=60) as source, open(packed, "wb") as target:
            total, done, shown = int(source.headers.get("Content-Length") or 0), 0, -1
            while block := source.read(1 << 20):
                target.write(block)
                done += len(block)
                if total and done * 10 // total > shown:
                    shown = done * 10 // total
                    print(f"  {shown * 10}% of {total / 1e6:.0f} MB")
        if total and done != total:
            raise OSError("the download stopped too early")
        print("  unpacking")
        shutil.rmtree(unpacked, ignore_errors=True)
        with tarfile.open(packed) as archive:
            archive.extractall(unpacked, filter="data")
        os.replace(os.path.join(unpacked, name), folder)
    except (OSError, tarfile.TarError) as error:
        sys.exit(f"The download of {name} failed: {error}\nCheck the internet and start again.")
    finally:
        shutil.rmtree(unpacked, ignore_errors=True)
        if os.path.exists(packed):
            os.remove(packed)
    return folder


class Ears:
    def __init__(self, size, language, threads):
        import sherpa_onnx
        folder = model_folder("asr-models", f"sherpa-onnx-whisper-{size}")
        self.lock = threading.Lock()
        self.model = sherpa_onnx.OfflineRecognizer.from_whisper(
            encoder=os.path.join(folder, f"{size}-encoder.int8.onnx"),
            decoder=os.path.join(folder, f"{size}-decoder.int8.onnx"),
            tokens=os.path.join(folder, f"{size}-tokens.txt"),
            language="" if language == "auto" else language, num_threads=threads)

    def hear(self, samples, rate):
        with self.lock:
            stream = self.model.create_stream()
            stream.accept_waveform(rate, samples)
            self.model.decode_stream(stream)
            return stream.result.text.strip()


class Voice:
    def __init__(self, name, threads):
        import sherpa_onnx
        folder = model_folder("tts-models", name)
        model = next(n for n in sorted(os.listdir(folder)) if n.endswith(".onnx"))
        data = os.path.join(folder, "espeak-ng-data")
        self.lock = threading.Lock()
        self.model = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(
                vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                    model=os.path.join(folder, model), lexicon="",
                    tokens=os.path.join(folder, "tokens.txt"),
                    data_dir=data if os.path.isdir(data) else ""),
                num_threads=threads)))

    def speak(self, text, speed):
        import numpy as np
        with self.lock:
            sound = self.model.generate(text, sid=0, speed=speed)
        samples = np.asarray(sound.samples, dtype=np.float32)
        if not len(samples):
            raise Problem(400, "There is nothing to say in this text.")
        memory = io.BytesIO()
        with wave.open(memory, "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(sound.sample_rate)
            f.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
        return memory.getvalue()


# ---------------------------------------------------------------- Ollama
class Ollama:
    def __init__(self, url, models):
        self.url, self.models = url.rstrip("/"), models

    def open(self, path, body=None, timeout=300):
        request = urllib.request.Request(self.url + path, data=body,
                                         headers={"Content-Type": "application/json"})
        try:
            return LOCAL.open(request, timeout=timeout)
        except urllib.error.HTTPError as error:
            text = error.read().decode(errors="replace")
            try:
                reason = json.loads(text)["error"]
                text = reason["message"] if isinstance(reason, dict) else reason
            except (ValueError, KeyError, TypeError):
                pass
            raise Problem(error.code, f"Ollama: {text}") from None
        except (OSError, http.client.HTTPException) as error:
            raise Problem(502, f"Ollama does not answer on this PC ({error}). "
                               "Start the Ollama app.") from None

    def prepare(self):
        """Get the missing models. Then load the one for talking, so that it answers quickly.

        A second model for pictures is loaded only when Maya looks at something.
        """
        if all([self.download(model) for model in self.models]):
            print("All models are here.")
        talking = self.models[0]
        try:
            print(f"Loading {talking} ...")
            self.keep(talking)
            print(f"{talking} is ready.")
        except (Problem, OSError) as problem:
            print(f"\n*** {problem}\n")

    def download(self, model):
        """Return True if the model is on this PC."""
        try:
            with self.open("/api/tags", timeout=10) as response:
                have = {m["name"] for m in json.load(response)["models"]}
            wanted = model if ":" in model else model + ":latest"
            if wanted not in have:
                print(f"Ollama downloads {model}. This can take a long time (only once).")
                with self.open("/api/pull", json.dumps({"model": model}).encode()) as answer:
                    shown = ""
                    for line in answer:
                        state = json.loads(line)
                        if "error" in state:
                            raise Problem(502, f"Ollama: {state['error']}")
                        part = state.get("completed", 0) * 10 // max(1, state.get("total", 1))
                        text = f"  {state.get('status', '')[:30]} {part * 10}%"
                        if text != shown:
                            print(text)
                            shown = text
            return True
        except Problem as problem:
            print(f"\n*** {problem}\n")
        except (OSError, ValueError, KeyError) as error:
            print(f"\n*** Ollama: {error}\n")
        return False

    def keep(self, model):
        """Load a model, or keep it in memory for one more hour."""
        with self.open("/api/generate",
                       json.dumps({"model": model, "keep_alive": "60m"}).encode()) as response:
            response.read()


# ---------------------------------------------------------------- the web server
class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"  # on Windows two servers could share one port


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60
    ears = voices = ollama = None
    token = ""
    seen = set()                           # the robots that came in

    def log_message(self, *_):
        pass

    def do_GET(self):
        self.answer({"/health": self.health, "/v1/models": self.models})

    def do_POST(self):
        self.answer({"/v1/chat/completions": self.chat,
                     "/v1/audio/transcriptions": self.transcribe,
                     "/v1/audio/speech": self.speak})

    def answer(self, pages):
        self.started = False
        begin, path, note = time.monotonic(), self.path.split("?")[0], ""
        try:
            if self.client_address[0] not in self.seen:
                self.seen.add(self.client_address[0])
                print(f"\n*** Connected: {self.client_address[0]}\n", flush=True)
            given = self.headers.get("Authorization", "").encode()
            if self.token and not hmac.compare_digest(given, f"Bearer {self.token}".encode()):
                self.close_connection = True       # the body was not read
                raise Problem(401, "Wrong token. Put it in config.toml as api_key.")
            if path not in pages:
                self.close_connection = True
                raise Problem(404, f"There is no {path} here.")
            note = pages[path]() or ""
        except Problem as problem:
            note = f"ERROR {problem}"
            self.fail(problem.code, str(problem))
        except (ConnectionError, TimeoutError):
            note, self.close_connection = "the robot closed the line", True
        except Exception as error:
            note = f"ERROR {type(error).__name__}: {error}"
            self.fail(500, note)
        if path != "/v1/models":
            print(f"{time.strftime('%H:%M:%S')}  {path[4:]:22} "
                  f"{time.monotonic() - begin:5.1f} s  {note}", flush=True)

    def fail(self, code, text):
        self.close_connection = True
        if not self.started:
            try:
                self.send(json.dumps({"error": {"message": text}}).encode(), code=code)
            except OSError:
                pass

    def send(self, data, kind="application/json", code=200):
        self.started = True
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        if not 0 <= length <= LARGEST_BODY:
            self.close_connection = True
            raise Problem(413, "The request is too large or has no length.")
        return self.rfile.read(length)

    def json_body(self):
        try:
            body = json.loads(self.body())
        except ValueError:
            raise Problem(400, "The request is not JSON.") from None
        if not isinstance(body, dict):
            raise Problem(400, "The request is not a JSON object.")
        return body

    def health(self):
        self.send(b'{"status": "ok"}')

    def models(self):
        self.send(json.dumps({"object": "list", "data": [
            {"id": model, "object": "model"} for model in self.ollama.models]}).encode())

    def transcribe(self):
        import numpy as np
        head = f"Content-Type: {self.headers.get('Content-Type', '')}\r\n\r\n".encode()
        form = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(head + self.body())
        parts = form.iter_parts() if form.is_multipart() else ()
        sound = next((p.get_payload(decode=True) for p in parts
                      if p.get_param("name", header="content-disposition") == "file"), None)
        if not sound:
            raise Problem(400, "The request has no sound file.")
        try:
            with wave.open(io.BytesIO(sound)) as f:
                rate, channels, width = f.getframerate(), f.getnchannels(), f.getsampwidth()
                data = f.readframes(f.getnframes())
        except (wave.Error, EOFError):
            raise Problem(400, "The sound is not a WAV file.") from None
        if width != 2:
            raise Problem(400, "The WAV file must have 16 bits.")
        samples = np.frombuffer(data, "<i2").reshape(-1, channels)[:, 0].astype("float32") / 32768
        text = self.ears.hear(samples, rate) if len(samples) > rate // 10 else ""
        self.send(json.dumps({"text": text}, ensure_ascii=False).encode())
        return f"{len(samples) / rate:.1f} s of speech"

    def speak(self):
        body = self.json_body()
        text = str(body.get("input", "")).strip()
        if not text:
            raise Problem(400, "There is no text to say.")
        try:
            speed = min(2.0, max(0.5, float(body.get("speed", 1))))
        except (TypeError, ValueError):
            speed = 1.0
        voice = self.voices["bn" if BANGLA.search(text) and "bn" in self.voices else "en"]
        self.send(voice.speak(text[:2000], speed), "audio/wav")
        return f"{len(text)} letters"

    def chat(self):
        """Hand the question to Ollama and pass the answer on while it is written."""
        body = self.json_body()
        model = body.setdefault("model", self.ollama.models[0])
        begin, first = time.monotonic(), None
        with self.ollama.open("/v1/chat/completions", json.dumps(body).encode()) as response:
            self.started = True
            self.send_response(200)
            self.send_header("Content-Type", response.headers.get("Content-Type", "text/plain"))
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            while block := response.read1(4096):
                first = first or time.monotonic() - begin
                self.wfile.write(block)
        if model == self.ollama.models[0]:
            threading.Thread(target=self.keep, args=(model,), daemon=True).start()
        return f"{model}, first words after {first or 0:.1f} s"

    def keep(self, model):
        try:
            self.ollama.keep(model)
        except (Problem, OSError):
            pass


def own_address():
    """This PC's address in the home network."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))        # sends nothing, only picks the network card
            return probe.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def call_robots(port):
    """Tell the home network every two seconds where this server is. Maya listens for it."""
    message = json.dumps({"maya_server": port}).encode()
    while True:
        try:
            addresses = set(socket.gethostbyname_ex(socket.gethostname())[2])
        except OSError:
            addresses = set()
        for address in addresses | {own_address()}:     # a PC can have several network cards
            if address.startswith("127."):
                continue
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as mouth:
                    mouth.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    mouth.bind((address, 0))
                    mouth.sendto(message, ("255.255.255.255", BEACON_PORT))
            except OSError:
                pass                       # this card is not connected
        time.sleep(2)


def main():
    parser = argparse.ArgumentParser(description="Maya's AI server")
    parser.add_argument("--port", type=int, default=8100)
    parser.add_argument("--model", default="qwen3.5:9b",
                        help="Ollama model for talking and pictures")
    parser.add_argument("--vision-model", default="",
                        help="another Ollama model for the pictures, if --model cannot see")
    parser.add_argument("--stt", choices=("tiny", "base", "small"), default="base",
                        help="Whisper size: small hears best, tiny is fastest")
    parser.add_argument("--language", default="en", help="en, bn or auto")
    parser.add_argument("--no-bangla-voice", action="store_true")
    parser.add_argument("--token", default="", help="the robot must send this word")
    parser.add_argument("--ollama", default="http://127.0.0.1:11434")
    options = parser.parse_args()
    sys.stdout.reconfigure(errors="replace")       # some Windows consoles lack letters

    threads = max(1, min(4, (os.cpu_count() or 2) // 2))
    try:
        Handler.ears = Ears(options.stt, options.language, threads)
        Handler.voices = {"en": Voice(ENGLISH_VOICE, threads)}
        if not options.no_bangla_voice:
            Handler.voices["bn"] = Voice(BANGLA_VOICE, threads)
    except ImportError as error:
        sys.exit(f"{error}\nRun this first: python -m pip install -r requirements.txt")
    Handler.ollama = Ollama(
        options.ollama, list(dict.fromkeys([options.model, options.vision_model or options.model])))
    Handler.token = options.token
    try:
        server = Server(("0.0.0.0", options.port), Handler)
    except OSError as error:
        sys.exit(f"Port {options.port} is not free: {error}\nIs the server already running?")
    print("\nHearing and voice are ready. Now start Maya: she finds this PC by herself.\n"
          'When she is here, this window says "Connected". If it does not, run '
          "allow_firewall.bat.\n"
          "If she still does not find it, put this line in her config.toml, under [local]:\n"
          f'\n    url = "http://{own_address()}:{options.port}/v1"\n'
          "\nKeep this window open. Press Ctrl+C to stop.\n", flush=True)
    threading.Thread(target=call_robots, args=(options.port,), daemon=True).start()
    threading.Thread(target=Handler.ollama.prepare, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
