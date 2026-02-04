# ESP32 Voice Assistant - Complete Beginner Guide

This guide will help you connect an ESP32 with a microphone and speaker to your voice assistant.

## What You Need to Buy

### Essential Components (~₹800-1000 total)

| Component | Where to Buy | Price |
|-----------|--------------|-------|
| **ESP32-S3 DevKit** | Amazon/Robu.in | ₹500-700 |
| **INMP441 I2S Microphone** | Amazon/Robu.in | ₹150-250 |
| **MAX98357A I2S Amplifier** | Amazon/Robu.in | ₹150-200 |
| **3W 4Ohm Speaker** | Local electronics shop | ₹50-100 |
| **Jumper Wires** | Any electronics shop | ₹50 |
| **Breadboard** | Any electronics shop | ₹50 |
| **Push Button** (optional) | Any electronics shop | ₹10 |

### Alternative (Simpler but Lower Quality)
- ESP32 DevKit + USB Microphone + 3.5mm Speaker (use laptop's audio jack)

---

## Step 1: Install Arduino IDE

1. Download Arduino IDE from: https://www.arduino.cc/en/software
2. Install it on your laptop
3. Open Arduino IDE

### Add ESP32 Board Support

1. Go to **File → Preferences**
2. In "Additional Board Manager URLs", add:
   ```
   https://raw.githubusercontent.com/espressif/arduino-esp32/gh-pages/package_esp32_index.json
   ```
3. Go to **Tools → Board → Boards Manager**
4. Search for "ESP32" and install **"esp32 by Espressif Systems"**

---

## Step 2: Wiring Diagram

### INMP441 Microphone → ESP32

```
INMP441 Pin    →    ESP32 Pin
---------------------------------
VDD            →    3.3V
GND            →    GND
L/R            →    GND (for left channel)
WS             →    GPIO 15
SCK            →    GPIO 14
SD             →    GPIO 32
```

### MAX98357A Amplifier → ESP32

```
MAX98357A Pin  →    ESP32 Pin
---------------------------------
VIN            →    5V (or VIN)
GND            →    GND
DIN            →    GPIO 25
BCLK           →    GPIO 26
LRC            →    GPIO 27
GAIN           →    (leave unconnected for 9dB gain)
SD             →    (leave unconnected, or connect to 3.3V to enable)
```

### Speaker → MAX98357A
```
Speaker +      →    MAX98357A Speaker+
Speaker -      →    MAX98357A Speaker-
```

### Push Button (Optional)
```
Button Pin 1   →    GPIO 0 (BOOT button, already on ESP32)
Button Pin 2   →    GND
```

---

## Visual Wiring Diagram

```
                    ┌─────────────────────────────────────┐
                    │            ESP32-S3                 │
                    │                                     │
   ┌────────────┐   │  3.3V ─────────────────── VDD      │   ┌──────────────┐
   │  INMP441   │   │  GND ──────────────────── GND      │   │  MAX98357A   │
   │   (Mic)    │───│  GPIO15 ─────────────────  WS      │───│   (Amp)      │
   │            │   │  GPIO14 ────────────────  SCK      │   │              │
   │            │   │  GPIO32 ────────────────  SD       │   │  5V ──── VIN │
   └────────────┘   │                                     │   │  GND ─── GND │
                    │  GPIO25 ────────────────────────────│───│  DIN         │
                    │  GPIO26 ────────────────────────────│───│  BCLK        │
                    │  GPIO27 ────────────────────────────│───│  LRC         │
                    │                                     │   │              │
                    │  GPIO0 (BOOT) ─── [BUTTON] ─── GND  │   │  Speaker+/- ├──🔊
                    │                                     │   └──────────────┘
                    └─────────────────────────────────────┘
```

---

## Step 3: Install Required Libraries

In Arduino IDE:
1. Go to **Sketch → Include Library → Manage Libraries**
2. Search and install:
   - **ArduinoJson** (by Benoit Blanchon)
   - **ESP32-audioI2S** (by Wolle/schreibfaul1) - for audio playback

---

## Step 4: Upload the Code

1. Connect ESP32 to laptop via USB
2. In Arduino IDE: **Tools → Board → ESP32S3 Dev Module** (or your ESP32 variant)
3. **Tools → Port → Select your COM port**
4. Copy the code from `esp32_voice_assistant.ino`
5. Update WiFi credentials and server IP
6. Click **Upload**

---

## Step 5: Find Your Laptop's IP Address

### On Linux:
```bash
ip addr show | grep "inet " | grep -v 127.0.0.1
```

### On Windows:
```cmd
ipconfig
```

Look for something like `192.168.1.xxx` - this is your laptop's IP.

---

## Step 6: Test It!

1. Make sure your voice assistant is running: `./start.sh`
2. Power on the ESP32
3. Press the BOOT button (GPIO 0) and speak
4. Release the button
5. Wait for the response to play!

---

## Troubleshooting

| Problem | Solution |
|---------|----------|
| ESP32 not detected | Install CP2102/CH340 USB driver |
| No audio from speaker | Check wiring, increase MAX98357A GAIN |
| Microphone not working | Check L/R pin is connected to GND |
| Can't connect to WiFi | Check SSID/password, ensure 2.4GHz network |
| Server connection failed | Check laptop IP, ensure firewall allows port 8000 |

---

## Next Steps

Once this works, you can:
1. Add a **wake word** ("Hey Assistant") using Edge Impulse
2. Put everything in a **3D printed case**
3. Add an **OLED display** for visual feedback
4. Make it **battery powered** with a LiPo battery

---

## Need Help?

- ESP32 Forums: https://esp32.com/
- Arduino Forums: https://forum.arduino.cc/
- Reddit: r/esp32
