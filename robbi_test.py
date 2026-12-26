#!/usr/bin/env python3
"""Robbi component test: screen, speaker and microphone.

Open in Geany on the Pi and press F5 (Execute). The first run offers to
switch on SPI and the I2S sound driver, then asks you to reboot.

Wiring (GPIO number / physical pin):
  1.3" ST7789 : SCL 11/23, SDA 10/19, RES 24/18, DC 25/22, CS 8/24 (if present)
                VCC and BLK to 3V3, GND to GND
  MAX98357A   : BCLK 18/12, LRC 19/35, DIN 21/40, VIN to 5V, GND to GND
  INMP441     : SCK 18/12, WS 19/35, SD 20/38, VDD to 3V3, GND and L/R to GND
"""
import importlib.util
import os
import shutil
import subprocess
import tempfile
import time
import wave

# ---- Settings you may want to change ----
VOLUME = 0.25            # speaker loudness, 0.0 to 1.0
SPI_HZ = 16_000_000      # lower to 4_000_000 if the picture is corrupted
SPI_MODE = 3             # screens without a CS pin need mode 3
INVERT_COLOURS = True    # change to False if colours look like a photo negative

# ---- Wiring (GPIO numbers) ----
PIN_DC = 25
PIN_RES = 24
SIZE = 240               # the screen is 240 x 240 pixels

RATE = 48000             # the I2S sound driver only runs at 48 kHz
CARDS_FILE = "/proc/asound/cards"
SPI_DEVICE = "/dev/spidev0.0"
CONFIG_FILES = ("/boot/firmware/config.txt", "/boot/config.txt")
SOUND_OVERLAY = "googlevoicehat-soundcard"   # speaker and mic on one I2S bus
OTHER_I2S = ("max98357a", "hifiberry", "i2s-", "adau7002", "iqaudio", "allo-",
             "justboom", "seeed", "wm8960", "rpi-dac")
MODULES = {"numpy": "python3-numpy", "PIL": "python3-pil",
           "spidev": "python3-spidev", "gpiozero": "python3-gpiozero",
           "lgpio": "python3-lgpio"}


def ask(question):
    while True:
        answer = input(question + " (y/n): ").strip().lower()
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False


# ------------------------------------------------------------------ setup
def find_card():
    """Return the ALSA name of the I2S sound card, or None."""
    try:
        with open(CARDS_FILE) as f:
            for line in f:
                if "googlevoi" in line and "[" in line:
                    return line.split("[", 1)[1].split("]", 1)[0].strip()
    except OSError:
        pass
    return None


def config_lines(path):
    with open(path) as f:
        return [line.split("#", 1)[0].strip() for line in f]


def setup_ready():
    """Check the Pi's settings. Offer to fix them. True when ready to test."""
    packages = [pkg for mod, pkg in MODULES.items()
                if importlib.util.find_spec(mod) is None]
    if not (shutil.which("aplay") and shutil.which("arecord")):
        packages.append("alsa-utils")
    spi_ok = os.path.exists(SPI_DEVICE)
    card_ok = find_card() is not None
    if not packages and spi_ok and card_ok:
        return True

    print("\nThe Pi needs some setup first:")
    if packages:
        print("  - install:", " ".join(packages))
    if not spi_ok:
        print("  - SPI (for the screen) is off")
    if not card_ok:
        print("  - the I2S sound driver (speaker and mic) is not loaded")

    config = next((p for p in CONFIG_FILES if os.path.exists(p)), None)
    if config is None:
        print("Could not find config.txt. Is this running on the Raspberry Pi?")
        return False
    lines = config_lines(config)
    add = []
    if not spi_ok and "dtparam=spi=on" not in lines:
        add.append("dtparam=spi=on")
    if not card_ok:
        clash = [l for l in lines if l.startswith("dtoverlay=")
                 and l.split("=", 1)[1].startswith(OTHER_I2S)]
        if clash:
            print(f"\nAnother sound driver is set in {config}:")
            for line in clash:
                print("   ", line)
            print("Put a # in front of that line, save, and run this test again:")
            print(f"    sudo nano {config}")
            return False
        if f"dtoverlay={SOUND_OVERLAY}" not in lines:
            add.append(f"dtoverlay={SOUND_OVERLAY}")

    if not packages and not add:
        print(f"\nThe settings are already in {config}.")
        print("Reboot the Pi if you have not done so since they were added:")
        print("    sudo reboot")
        print("If you already rebooted, copy this whole message and send it to me.")
        return False

    if not ask("\nDo this setup now?"):
        return False
    try:
        if packages:
            subprocess.run(["sudo", "apt-get", "update"], check=True)
            subprocess.run(["sudo", "apt-get", "install", "-y", *packages], check=True)
        if add:
            subprocess.run(["sudo", "cp", config, config + ".robbi-backup"], check=True)
            text = "\n[all]\n# Added by robbi_test.py\n" + "\n".join(add) + "\n"
            subprocess.run(["sudo", "tee", "-a", config], input=text, text=True,
                           stdout=subprocess.DEVNULL, check=True)
    except subprocess.CalledProcessError as error:
        print("Setup failed:", error)
        return False
    if add:
        print("\nSetup done. Now reboot, then run this test again:")
        print("    sudo reboot")
        return False
    print("\nSetup done. Run this test again.")
    return False


# ----------------------------------------------------------------- screen
class Screen:
    def __init__(self):
        import spidev
        from gpiozero import OutputDevice
        self.dc = OutputDevice(PIN_DC)
        self.res = OutputDevice(PIN_RES, initial_value=True)
        self.spi = spidev.SpiDev()
        self.spi.open(0, 0)
        self.spi.max_speed_hz = SPI_HZ
        self.spi.mode = SPI_MODE

        time.sleep(0.05)
        self.res.off()
        time.sleep(0.05)
        self.res.on()
        time.sleep(0.15)
        self.command(0x01)                 # software reset
        time.sleep(0.15)
        self.command(0x11)                 # wake up
        time.sleep(0.15)
        self.command(0x3A, [0x55])         # 16-bit colour
        self.command(0x36, [0x00])         # normal direction, RGB
        self.command(0x21 if INVERT_COLOURS else 0x20)
        self.command(0x13)                 # normal mode
        self.command(0x29)                 # display on
        time.sleep(0.05)

    def command(self, code, data=()):
        self.dc.off()
        self.spi.writebytes([code])
        if data:
            self.dc.on()
            self.spi.writebytes(list(data))

    def show(self, image):
        import numpy as np
        rgb = np.asarray(image.convert("RGB"), dtype=np.uint16)
        r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
        pixels = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
        last = SIZE - 1
        self.command(0x2A, [0, 0, 0, last])
        self.command(0x2B, [0, 0, 0, last])
        self.command(0x2C)
        self.dc.on()
        self.spi.writebytes2(pixels.astype(">u2").tobytes())

    def close(self):
        self.spi.close()
        self.dc.close()
        self.res.close()


def face():
    from PIL import Image, ImageDraw
    image = Image.new("RGB", (SIZE, SIZE), "black")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, SIZE - 1, SIZE - 1), outline="white", width=3)
    for x in (45, 145):
        draw.rounded_rectangle((x, 60, x + 50, 130), radius=20, fill="cyan")
    draw.arc((80, 130, 160, 190), 20, 160, fill="cyan", width=8)
    draw.text((85, 210), "ROBBI TEST", fill="yellow")
    return image


def test_screen():
    from PIL import Image
    print("\n--- SCREEN TEST ---")
    print("Watch the screen: red, green, blue, white, then a face.")
    screen = Screen()
    try:
        for name, colour in (("red", (255, 0, 0)), ("green", (0, 255, 0)),
                             ("blue", (0, 0, 255)), ("white", (255, 255, 255))):
            print("  now:", name)
            screen.show(Image.new("RGB", (SIZE, SIZE), colour))
            time.sleep(1.5)
        screen.show(face())
        print("  now: face")
        passed = ask("Did you see all four colours in that order, then the face?")
    finally:
        screen.close()
    if not passed:
        print("Things to check:")
        print("  Dark screen       : VCC and BLK to 3V3, GND to GND")
        print("  Lit but no picture: SCL pin 23, SDA pin 19, RES pin 18, DC pin 22, CS pin 24")
        print("  Broken picture    : shorter wires, or SPI_HZ = 4_000_000 at the top")
        print("  Negative colours  : INVERT_COLOURS = False at the top")
    return passed


# ------------------------------------------------------------------ sound
def device():
    return f"plughw:CARD={find_card()},DEV=0"


def make_tone(frequency, seconds):
    import numpy as np
    t = np.arange(int(RATE * seconds)) / RATE
    tone = np.sin(2 * np.pi * frequency * t)
    fade = int(RATE * 0.02)
    ramp = np.linspace(0, 1, fade)
    tone[:fade] *= ramp
    tone[-fade:] *= ramp[::-1]
    return tone


def play(samples):
    """Play samples (-1.0 to 1.0) on the speaker."""
    import numpy as np
    mono = (np.clip(samples, -1, 1) * 32767).astype("<i2")
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "play.wav")
        with wave.open(path, "wb") as f:
            f.setnchannels(2)
            f.setsampwidth(2)
            f.setframerate(RATE)
            f.writeframes(np.repeat(mono, 2).tobytes())
        run_audio(["aplay", "-q", "-D", device(), path])


def record_command(seconds, path):
    return ["arecord", "-q", "-D", device(), "-t", "raw", "-f", "S32_LE",
            "-r", str(RATE), "-c", "2", "-d", str(seconds), path]


def run_audio(command):
    result = subprocess.run(command, capture_output=True, text=True, timeout=60)
    if result.returncode:
        raise RuntimeError(f"{command[0]} failed: {result.stderr.strip()}")


def load_recording(path):
    """Return (left, right) as -1.0 to 1.0, without the mic's start-up click."""
    import numpy as np
    raw = np.fromfile(path, dtype="<i4")
    raw = raw[: len(raw) // 2 * 2].reshape(-1, 2)[RATE // 2:]
    if len(raw) < RATE // 2:
        raise RuntimeError("the recording is too short")
    return raw[:, 0] / 2**31, raw[:, 1] / 2**31


def record(seconds):
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "mic.raw")
        run_audio(record_command(seconds, path))
        return load_recording(path)


def voice_band(samples):
    """Keep 150 to 6000 Hz, which removes hum and the mic's DC offset."""
    import numpy as np
    spectrum = np.fft.rfft(samples - samples.mean())
    hz = np.fft.rfftfreq(len(samples), 1 / RATE)
    spectrum[(hz < 150) | (hz > 6000)] = 0
    return np.fft.irfft(spectrum, len(samples))


def loudness(samples):
    """Loudness in dB of each 0.1 second piece."""
    import numpy as np
    size = RATE // 10
    pieces = samples[: len(samples) // size * size].reshape(-1, size)
    return 20 * np.log10(np.sqrt((pieces ** 2).mean(axis=1)) + 1e-9)


def mic_problem(left, right):
    """Return a wiring hint if the mic sends no real data, otherwise None."""
    if left.max() - left.min() > 1e-6:
        return None
    if right.max() - right.min() > 1e-6:
        return "Sound is on the wrong channel. Connect the mic's L/R pin to GND."
    return ("The mic sends no data. Check SD to pin 38, SCK to pin 12, "
            "WS to pin 35, VDD to 3V3 and GND.")


def test_speaker():
    import numpy as np
    print("\n--- SPEAKER TEST ---")
    print("You should hear four rising notes, twice.")
    notes = np.concatenate([make_tone(f, 0.4) for f in (440, 554, 659, 880)])
    for _ in range(2):
        play(notes * VOLUME)
        time.sleep(0.3)
    passed = ask("Did you hear the notes clearly?")
    if not passed:
        print("Things to check:")
        print("  Silent    : VIN to 5V, GND, DIN to pin 40, BCLK to pin 12, LRC to pin 35")
        print("  Still none: speaker wires on the amplifier's + and - outputs")
        print("  Too quiet : raise VOLUME at the top, for example to 0.5")
        print("  Crackling : lower VOLUME, and check the 5V supply and GND")
    return passed


def test_mic():
    import numpy as np
    print("\n--- MICROPHONE TEST ---")
    input("Step 1: stay quiet for 3 seconds. Press Enter to start.")
    left, right = record(3)
    problem = mic_problem(left, right)
    if problem:
        print(problem)
        return False
    quiet = float(np.median(loudness(voice_band(left))))

    input("Step 2: talk near the mic for 5 seconds. Press Enter, then talk.")
    print("  Recording...")
    left, right = record(5)
    problem = mic_problem(left, right)
    if problem:
        print(problem)
        return False
    voice = voice_band(left)
    speech = float(np.percentile(loudness(voice), 90))
    print(f"  Quiet: {quiet:.0f} dB   Talking: {speech:.0f} dB")

    if quiet > -25:
        print("The mic is very noisy. Check GND, SD and SCK for loose wires.")
        return False
    if speech < quiet + 10:
        print("Your voice was not much louder than the room.")
        print("Try again closer to the mic, then check its wires.")
        return False
    print("The mic hears you.")
    print("  Playing your voice back on the speaker...")
    gain = min(200.0, VOLUME * 2 / max(float(np.abs(voice).max()), 1e-6))
    play(voice * gain)
    return ask("Could you understand your recorded voice?")


def test_together():
    """Play a beep and check that the mic hears it at the same time."""
    import numpy as np
    print("\n--- SPEAKER + MIC TOGETHER ---")
    print("Stay quiet. The speaker beeps and the mic listens.")
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "both.raw")
        recorder = subprocess.Popen(record_command(5, path),
                                    stderr=subprocess.PIPE, text=True)
        try:
            time.sleep(2.5)
            play(make_tone(1000, 1.0) * VOLUME)
            _, errors = recorder.communicate(timeout=20)
        finally:
            if recorder.poll() is None:
                recorder.kill()
                recorder.wait()
        if recorder.returncode:
            raise RuntimeError(f"arecord failed: {errors.strip()}")
        left, right = load_recording(path)
    problem = mic_problem(left, right)
    if problem:
        print(problem)
        return False

    size = RATE // 10
    pieces = left[: len(left) // size * size].reshape(-1, size)
    wave_1k = np.exp(-2j * np.pi * 1000 * np.arange(size) / RATE) * np.hanning(size)
    level = 20 * np.log10(np.abs(pieces @ wave_1k) / size + 1e-9)
    before = float(np.median(level[:12]))      # the beep starts after this
    beep = float(np.percentile(level[12:], 85))
    print(f"  1000 Hz before: {before:.0f} dB   during the beep: {beep:.0f} dB")
    if beep > before + 10:
        print("The mic heard the speaker.")
        return True
    print("The mic did not hear the beep. Move it closer to the speaker,")
    print("or raise VOLUME at the top, and try again.")
    return False


# ------------------------------------------------------------------- menu
TESTS = {"1": ("Screen", test_screen), "2": ("Speaker", test_speaker),
         "3": ("Microphone", test_mic), "4": ("Speaker + mic", test_together)}


def run_test(name, function):
    try:
        return function()
    except Exception as error:
        print(f"{name} test stopped with an error: {type(error).__name__}: {error}")
        return False


def main():
    print("=== ROBBI COMPONENT TEST ===")
    if not setup_ready():
        return
    results = {}
    while True:
        print("\n1 Screen   2 Speaker   3 Microphone   4 Speaker + mic   a All   q Quit")
        choice = input("Choose: ").strip().lower()
        if choice == "q":
            break
        if choice != "a" and choice not in TESTS:
            continue
        for key in (TESTS if choice == "a" else choice):
            name, function = TESTS[key]
            results[name] = run_test(name, function)
        print("\n=== RESULTS ===")
        for name, passed in results.items():
            print(f"  {name:14} {'PASS' if passed else 'FAIL'}")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.")
