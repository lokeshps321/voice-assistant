/*
 * ESP32 Voice Assistant - Simple Version
 * 
 * This SIMPLER version uses:
 * - Built-in ADC for analog microphone
 * - Built-in DAC for speaker (lower quality but easier wiring)
 * 
 * Hardware:
 * - ESP32 (any variant)
 * - Electret Microphone Module (with amplifier like MAX4466)
 * - Small speaker + transistor OR piezo buzzer
 * - Push button
 * 
 * Note: For better audio quality, use the I2S version instead.
 */

#include <WiFi.h>
#include <HTTPClient.h>

// ==================== CONFIGURATION ====================
// UPDATE THESE VALUES!

const char* WIFI_SSID = "YOUR_WIFI_NAME";
const char* WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";
const char* SERVER_IP = "192.168.1.100";       // Your laptop's IP
const int SERVER_PORT = 8000;

// ==================== PIN DEFINITIONS ====================

#define MIC_PIN 34         // ADC pin for microphone (GPIO 34, 35, 36, 39 are input only)
#define SPEAKER_PIN 25     // DAC pin for speaker (GPIO 25 or 26 only!)
#define BUTTON_PIN 0       // BOOT button

// ==================== AUDIO SETTINGS ====================

#define SAMPLE_RATE 8000   // 8kHz (lower than I2S version)
#define RECORD_SECONDS 4   // Max 4 seconds (memory limited)
#define SAMPLES_PER_MS (SAMPLE_RATE / 1000)

// Audio buffer (4 seconds at 8kHz = 32KB)
#define MAX_SAMPLES (SAMPLE_RATE * RECORD_SECONDS)
int16_t* audioSamples = nullptr;
size_t sampleCount = 0;

// ==================== WIFI ====================

void connectWiFi() {
    Serial.print("Connecting to WiFi");
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    
    while (WiFi.status() != WL_CONNECTED) {
        delay(500);
        Serial.print(".");
    }
    
    Serial.println();
    Serial.print("[OK] Connected! IP: ");
    Serial.println(WiFi.localIP());
}

// ==================== RECORDING ====================

void recordAudio() {
    Serial.println("[REC] Recording...");
    sampleCount = 0;
    
    unsigned long sampleInterval = 1000000 / SAMPLE_RATE;  // microseconds
    unsigned long lastSample = micros();
    
    // Record while button pressed
    while (digitalRead(BUTTON_PIN) == LOW && sampleCount < MAX_SAMPLES) {
        if (micros() - lastSample >= sampleInterval) {
            lastSample = micros();
            
            // Read ADC (12-bit, 0-4095)
            int raw = analogRead(MIC_PIN);
            
            // Convert to signed 16-bit (-32768 to 32767)
            audioSamples[sampleCount] = (raw - 2048) * 16;
            sampleCount++;
        }
    }
    
    Serial.printf("[REC] Recorded %d samples (%.1f sec)\n", 
                  sampleCount, (float)sampleCount / SAMPLE_RATE);
}

// ==================== SEND TO SERVER ====================

String sendToServer() {
    if (sampleCount == 0) return "";
    
    Serial.println("[NET] Sending to server...");
    
    HTTPClient http;
    String url = String("http://") + SERVER_IP + ":" + SERVER_PORT + "/esp32/voice";
    
    http.begin(url);
    http.addHeader("Content-Type", "audio/wav");
    http.setTimeout(30000);
    
    // Create WAV buffer
    size_t dataSize = sampleCount * 2;  // 16-bit samples
    size_t wavSize = 44 + dataSize;
    uint8_t* wavBuffer = (uint8_t*)malloc(wavSize);
    
    if (!wavBuffer) {
        Serial.println("[ERROR] Memory allocation failed!");
        return "";
    }
    
    // WAV header (simplified)
    memcpy(wavBuffer, "RIFF", 4);
    *(uint32_t*)(wavBuffer + 4) = wavSize - 8;
    memcpy(wavBuffer + 8, "WAVEfmt ", 8);
    *(uint32_t*)(wavBuffer + 16) = 16;        // Chunk size
    *(uint16_t*)(wavBuffer + 20) = 1;         // PCM format
    *(uint16_t*)(wavBuffer + 22) = 1;         // Mono
    *(uint32_t*)(wavBuffer + 24) = SAMPLE_RATE;
    *(uint32_t*)(wavBuffer + 28) = SAMPLE_RATE * 2;  // Byte rate
    *(uint16_t*)(wavBuffer + 32) = 2;         // Block align
    *(uint16_t*)(wavBuffer + 34) = 16;        // Bits per sample
    memcpy(wavBuffer + 36, "data", 4);
    *(uint32_t*)(wavBuffer + 40) = dataSize;
    
    // Copy audio data
    memcpy(wavBuffer + 44, audioSamples, dataSize);
    
    int httpCode = http.POST(wavBuffer, wavSize);
    free(wavBuffer);
    
    String response = "";
    if (httpCode == 200) {
        response = http.getString();
        Serial.println("[NET] Got response!");
    } else {
        Serial.printf("[ERROR] HTTP code: %d\n", httpCode);
    }
    
    http.end();
    return response;
}

// ==================== PLAY AUDIO ====================

void playFromServer() {
    Serial.println("[PLAY] Fetching audio...");
    
    HTTPClient http;
    String url = String("http://") + SERVER_IP + ":" + SERVER_PORT + "/esp32/audio";
    
    http.begin(url);
    int httpCode = http.GET();
    
    if (httpCode == 200) {
        int len = http.getSize();
        WiFiClient* stream = http.getStreamPtr();
        
        // Skip WAV header
        uint8_t header[44];
        stream->readBytes(header, 44);
        
        Serial.println("[PLAY] Playing audio...");
        
        // Play using DAC (8-bit output)
        while (stream->available()) {
            // Read 16-bit sample
            int16_t sample;
            stream->readBytes((uint8_t*)&sample, 2);
            
            // Convert to 8-bit for DAC (0-255)
            uint8_t dacValue = (sample / 256) + 128;
            dacWrite(SPEAKER_PIN, dacValue);
            
            // Delay for sample rate (24kHz from Kokoro TTS)
            delayMicroseconds(41);  // ~24kHz
        }
        
        dacWrite(SPEAKER_PIN, 128);  // Neutral position
        Serial.println("[PLAY] Done!");
    } else {
        Serial.printf("[ERROR] HTTP code: %d\n", httpCode);
    }
    
    http.end();
}

// ==================== SIMPLE BEEP FEEDBACK ====================

void beep(int frequency, int duration) {
    int period = 1000000 / frequency;
    int cycles = (duration * 1000) / period;
    
    for (int i = 0; i < cycles; i++) {
        dacWrite(SPEAKER_PIN, 255);
        delayMicroseconds(period / 2);
        dacWrite(SPEAKER_PIN, 0);
        delayMicroseconds(period / 2);
    }
    dacWrite(SPEAKER_PIN, 128);
}

// ==================== SETUP ====================

void setup() {
    Serial.begin(115200);
    delay(1000);
    
    Serial.println("\n===========================");
    Serial.println("  ESP32 Voice Assistant");
    Serial.println("     (Simple Version)");
    Serial.println("===========================\n");
    
    // Allocate audio buffer
    audioSamples = (int16_t*)malloc(MAX_SAMPLES * sizeof(int16_t));
    if (!audioSamples) {
        Serial.println("[ERROR] Memory allocation failed!");
        while(1);
    }
    
    // Configure pins
    pinMode(BUTTON_PIN, INPUT_PULLUP);
    analogReadResolution(12);
    analogSetAttenuation(ADC_11db);
    
    // Connect WiFi
    connectWiFi();
    
    // Ready beep
    beep(1000, 200);
    
    Serial.println("\n[READY] Press BOOT button and speak!\n");
}

// ==================== LOOP ====================

void loop() {
    if (digitalRead(BUTTON_PIN) == LOW) {
        delay(50);  // Debounce
        
        if (digitalRead(BUTTON_PIN) == LOW) {
            beep(800, 100);  // Start beep
            
            recordAudio();
            
            beep(1200, 100);  // End beep
            
            String result = sendToServer();
            if (result.length() > 0) {
                playFromServer();
            }
            
            Serial.println("[READY] Press button to speak again\n");
        }
    }
    
    delay(10);
}
