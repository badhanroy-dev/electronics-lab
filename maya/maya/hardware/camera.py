"""The Pi camera. It opens when a picture is needed and closes when nobody uses it.

Every feature shares this one camera, from any thread.
"""
import io
import threading
import time

from PIL import Image

from ..errors import RobotError

CLOSE_AFTER = 20                           # seconds without use


class Camera:
    def __init__(self, settings):
        self.settings = settings
        self._lock = threading.RLock()
        self._camera = None
        self._used = 0.0
        self._closer = None

    def frame(self):
        """The newest picture as a 640 x 480 PIL image."""
        return self._take("main")

    def photo(self):
        """A larger picture, 1296 x 972, for saving."""
        with self._lock:
            self._open()
            try:
                self._used = time.monotonic()
                still = self._camera.create_still_configuration(
                    main={"size": (1296, 972), "format": "BGR888"}, buffer_count=1)
                array = self._camera.switch_mode_and_capture_array(still, "main")
            except Exception as error:
                self._shut()
                raise RobotError(f"The camera failed: {error}") from None
            return self._turn(Image.fromarray(array))

    def _take(self, stream):
        with self._lock:
            self._open()
            try:
                self._used = time.monotonic()
                array = self._camera.capture_array(stream)
            except Exception as error:
                self._shut()
                raise RobotError(f"The camera failed: {error}") from None
            return self._turn(Image.fromarray(array))

    def _turn(self, image):
        return image.rotate(180) if self.settings.rotate == 180 else image

    def _open(self):
        if self._camera is not None:
            return
        try:
            from picamera2 import Picamera2
        except ImportError:
            raise RobotError("The camera software is missing. Run: "
                             "sudo apt install -y python3-picamera2") from None
        camera = None
        try:
            if not Picamera2.global_camera_info():
                raise RobotError("No camera found. Check the ribbon cable, then reboot.")
            camera = Picamera2()
            # Picamera2 calls the order red, green, blue "BGR888".
            camera.configure(camera.create_video_configuration(
                main={"size": (640, 480), "format": "BGR888"}, buffer_count=3))
            camera.start()
        except RobotError:
            raise
        except Exception as error:
            if camera is not None:
                camera.close()
            raise RobotError(f"The camera did not start: {error}") from None
        self._camera = camera
        time.sleep(0.8)                    # brightness and colours settle
        self._closer = threading.Thread(target=self._close_when_idle, daemon=True)
        self._closer.start()

    def _close_when_idle(self):
        me = threading.current_thread()
        while True:
            time.sleep(2)
            with self._lock:
                if self._camera is None or self._closer is not me:
                    return
                if time.monotonic() - self._used > CLOSE_AFTER:
                    self._shut()
                    return

    def _shut(self):
        camera, self._camera = self._camera, None
        if camera is not None:
            try:
                camera.stop()
            finally:
                camera.close()

    def close(self):
        with self._lock:
            self._shut()


def to_jpeg(image, longest=640):
    """A small JPEG for the AI model."""
    image = image.copy()
    image.thumbnail((longest, longest))
    memory = io.BytesIO()
    image.save(memory, "JPEG", quality=85)
    return memory.getvalue()
