"""Every GPIO number in one place, from robbi-wiring-final. Nothing may be used twice.

GPIO16 must stay free: the sound driver uses it.
GPIO7 is only free with the line dtoverlay=spi0-1cs in /boot/firmware/config.txt.
"""
# In use now
SCREEN_DC, SCREEN_RESET = 25, 24
SCREEN_SPI = {"clock": 11, "data": 10, "select": 8}
SOUND = {"clock": 18, "word": 19, "mic": 20, "speaker": 21, "driver": 16}

# Ready for the gas and patrol features
I2C = {"sda": 2, "scl": 3}                 # MPU-6050 (0x68) and ADS1115 (0x48)
ADC_GAS, ADC_BATTERY = 0, 1                # ADS1115 inputs; gas x 1.5, battery x 3
MOTOR_LEFT, MOTOR_RIGHT = (4, 17), (22, 23)    # TB6612 IN1, IN2: PWM on one, 0 on the other
MOTOR_ENABLE = 26                          # TB6612 STBY: high = motors on
SONAR_LEFT = {"trig": 27, "echo": 5}
SONAR_RIGHT = {"trig": 6, "echo": 7}
PIR, LED = 13, 12


def all_pins():
    return [SCREEN_DC, SCREEN_RESET, *SCREEN_SPI.values(), *SOUND.values(), *I2C.values(),
            *MOTOR_LEFT, *MOTOR_RIGHT, MOTOR_ENABLE, *SONAR_LEFT.values(),
            *SONAR_RIGHT.values(), PIR, LED]
