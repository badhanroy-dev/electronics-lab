# Maya

A small robot companion that talks, sees and plays. The AI runs on your own PC, and Maya
reaches it over Wi-Fi. After the setup nothing goes to the internet.

| Folder | Runs on | What it is |
| --- | --- | --- |
| `server/` | PC | hearing, thinking and voice |
| `run_maya.py`, `config.toml`, `maya/` | Raspberry Pi | the robot |

## 1. PC (Windows)

1. Install Ollama from https://ollama.com/download and start it.
2. Unpack `maya.zip` ("Extract All"), open the `server` folder and double-click `start_server.bat`. If it does not find
   Python, open "Anaconda Prompt", go to the folder with `cd`, and type `start_server.bat`.
3. The first start downloads about 7 GB. Later starts take seconds.
4. When Windows asks about the firewall, allow **private networks**. Your Wi-Fi must be set to
   "Private" in the Windows network settings.
5. The window shows a line like `url = "http://192.168.0.23:8100/v1"`. You need it in part 2.

Keep the window open while you use Maya. Everybody in your Wi-Fi can use this server. To stop
that, start it with `start_server.bat --token SECRET` and write the same word in `api_key`.

One model, `qwen3.5:9b`, does the talking and looks at pictures. Maya tells it with every question
not to think first (`thinking = false` in `config.toml`), so there is nothing to switch off on
the PC. The model needs about 8 GB of memory. With 16 GB in the PC, close other large programs.

If she is too slow, or Ollama says that memory is missing, use the smaller `qwen3.5:4b`: start
`start_server.bat --model qwen3.5:4b` and write `"qwen3.5:4b"` for `chat_model` and
`vision_model` in `config.toml`. Update Ollama if it says that it does not know the model.

**Intel Iris Xe or other built-in graphics:** Ollama finds them, but does not use them unless you
allow it. In a Command Prompt, type `setx OLLAMA_IGPU_ENABLE 1`. Then quit Ollama with its icon
next to the clock, start it again, and restart `start_server.bat`. When Maya has answered once,
`ollama ps` should show "GPU" under PROCESSOR. If answers get worse or Ollama fails, undo it with
`setx OLLAMA_IGPU_ENABLE 0` and restart Ollama.

Bangla: `start_server.bat --language bn --stt small`. Maya's voice then speaks Bangla answers.
Hearing Bangla is much weaker than English with these small models. The games speak English.

## 2. Raspberry Pi

`robbi_test.py` already switched on the screen and the sound. Copy this whole folder to the Pi
and run this once in a terminal:

    sudo apt install -y python3-picamera2 python3-numpy python3-pil python3-spidev python3-gpiozero

Open `config.toml`, write the `url` line from the PC under `[local]`, and save. Then open
`run_maya.py` in Geany and press F5.

The camera is optional. Without it, everything else works.

## 3. Talking to Maya

Say her name first: "Maya, how are you?" For 25 seconds after an answer you need not repeat it.

| Say | She does |
| --- | --- |
| "take a photo" | counts down, saves it in `~/Maya/photos` |
| "what do you see?", "what am I holding?", "read this" | looks through the camera |
| "live view" ... "stop" | shows the camera on her screen (she does not record or watch video) |
| "show my photos" | shows the newest five |
| "let's play a game" | guess the number, quiz, rock paper scissors, treasure hunt |
| "remember that ..." / "forget everything" | keeps or clears her memory |
| anything else | talks with you |

Keys: Enter talk or stop her, `h` hands-free, `m` microphone check, `+` `-` volume,
`f` animation speed, `q` quit. You can also type a sentence instead of saying it.

## 4. Adding gas detection and patrol

A feature is one file, `maya/features/<name>.py`, with a class `Feature`. Add its name to
`features` in `config.toml`; no other file changes. All pins are already in
`maya/hardware/pins.py`. A section such as `[gas]` in `config.toml` arrives as
`robot.settings.gas`.

These two show how the parts connect. They are patterns, not finished features.

```python
# maya/features/gas.py
import threading
from . import BaseFeature

WARNING = "Danger! I smell gas. Open the windows!"

class Feature(BaseFeature):
    name = "gas"

    def start(self):
        self.level, self.running = 0.0, True
        self.robot.prepare_speech([WARNING])       # so that it also works with the PC off
        threading.Thread(target=self.watch, daemon=True).start()

    def watch(self):
        while self.running:
            self.level = read_sensor()             # to be written: ADS1115, input A0
            if self.level > self.robot.settings.gas.limit:
                self.robot.alert(WARNING)          # stops talk and games, sounds a siren
            threading.Event().wait(1)

    def stop(self):
        self.running = False

    def context(self):
        return f"The gas sensor shows {self.level:.1f} volts."    # Maya can answer questions
```

```python
# maya/features/patrol.py
from .. import words
from . import BaseFeature

class Feature(BaseFeature):
    name = "patrol"

    def start(self):
        self.robot.events.on("busy_started", self.stand_still)    # somebody talks to her
        self.robot.events.on("busy_ended", self.drive_on)
        self.robot.events.on("alert", lambda text: self.stand_still())

    def handle(self, text):
        if not words.says(text, "patrol"):
            return False
        self.robot.say("I start my patrol.")
        return True

    def stand_still(self): ...
    def drive_on(self): ...
```

## 5. When something is wrong

| You see | Do this |
| --- | --- |
| "I cannot reach the AI server" | Is the PC on, the server window open, the address right? The PC's address can change: compare it with the server window. Check the firewall. |
| She does not react to her name | Press `m`. If the recording is fine, look at the lines "(not for me: ...)": they show what she understood. Add her misspelled name to `wake_words`. |
| She reacts to noise | Raise `speech_above_noise`. |
| The picture is broken | Lower `spi_hz` to 8000000. |
| The animation is not smooth | Set `spi_hz = 32000000`. Go back if the picture breaks. |
| The server window seems frozen | Click in it and press Enter. Windows stops a program while you select its text. |
| "Ollama does not answer" | Start the Ollama app on the PC. |

Tests without hardware: `python3 -m unittest discover tests`
