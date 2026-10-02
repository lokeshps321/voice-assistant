/*
 * ESP32 Voice Assistant Client
 * 
 * This code records audio from an I2S microphone, sends it to your laptop
 * for processing, and plays back the response through an I2S speaker.
 * 
 * Hardware Required:
 * - ESP32-S3 (recommended) or ESP32
 * - INMP441 I2S Microphone
 * - MAX98357A I2S Amplifier + Speaker
 * 
 * Wiring: See README.md
 */

#include <WiFi.h>
#include <HTTPClient.h>
#include <driver/i2s.h>

// ==================== CONFIGURATION ====================
// UPDATE THESE VALUES!

const char* WIFI_SSID = "LIBRARY 1";      // Your WiFi name
const char* WIFI_PASSWORD = "12345678";  // Your WiFi password
const char* SERVER_IP = "192.168.195.98";      // Your laptop's IP address
const int SERVER_PORT = 8000;                   // Voice assistant port

// ==================== PIN DEFINITIONS ====================

// Microphone (INMP441) pins
#define I2S_MIC_WS 12
#define I2S_MIC_SCK 14
#define I2S_MIC_SD 32

// Speaker (MAX98357A) pins  
#define I2S_SPK_BCLK 26
#define I2S_SPK_LRC 27
#define I2S_SPK_DIN 25

// Button pin (use BOOT button on ESP32)
#define BUTTON_PIN 33

// ==================== AUDIO SETTINGS ====================

#define SAMPLE_RATE 16000        // 16kHz for speech recognition
#define SAMPLE_BITS 16           // 16-bit audio
#define RECORD_SECONDS 3         // Max recording time (reduced for ESP32 RAM)
#define BUFFER_SIZE 512

// I2S port assignments
#define I2S_MIC_PORT I2S_NUM_0
#define I2S_SPK_PORT I2S_NUM_1

// ==================== GLOBAL VARIABLES ====================

bool isRecording = false;
bool buttonPressed = false;

// Audio buffer: +44 bytes for WAV header so we can send in-place (no second malloc)
#define MAX_AUDIO_SIZE (SAMPLE_RATE * RECORD_SECONDS * 2)
#define WAV_HEADER_SIZE 44
uint8_t* audioBuffer = nullptr;  // Points to start (WAV header area)
size_t audioSize = 0;            // Size of raw audio data only

// ==================== I2S CONFIGURATION ====================

void setupMicrophone() {
    i2s_config_t i2s_config = {
        .mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_RX),
        .sample_rate = SAMPLE_RATE,
        .bits_per_sample = I2S_BITS_PER_SAMPLE_32BIT,  // INMP441 outputs 32-bit frames
        .channel_format = I2S_CHANNEL_FMT_ONLY_LEFT,   // L/R pin to GND = left channel
        .communication_format = I2S_COMM_FORMAT_STAND_I2S,
        .intr_alloc_flags = ESP_INTR_FLAG_LEVEL1,
        .dma_buf_count = 4,
        .dma_buf_len = BUFFER_SIZE,
        .use_apll = false,
        .tx_desc_auto_clear = false,
        .fixed_mclk = 0
    };

    i2s_pin_config_t pin_config = {
        .bck_io_num = I2S_MIC_SCK,
        .ws_io_num = I2S_MIC_WS,
        .data_out_num = I2S_PIN_NO_CHANGE,
        .data_in_num = I2S_MIC_SD
    };

    i2s_driver_install(I2S_MIC_PORT, &i2s_config, 0, NULL);
    i2s_set_pin(I2S_MIC_PORT, &pin_config);
    i2s_zero_dma_buffer(I2S_MIC_PORT);
    
    Serial.println("[OK] Microphone initialized (32-bit mode)");
}

void setupSpeaker() {
    i2s_config_t i2s_config = {
        .mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_TX),
        .sample_rate = 24000,  // Kokoro TTS outputs 24kHz
        .bits_per_sample = I2S_BITS_PER_SAMPLE_16BIT,
        .channel_format = I2S_CHANNEL_FMT_ONLY_LEFT,
        .communication_format = I2S_COMM_FORMAT_STAND_I2S,
        .intr_alloc_flags = ESP_INTR_FLAG_LEVEL1,
        .dma_buf_count = 4,
        .dma_buf_len = BUFFER_SIZE,
        .use_apll = false,
        .tx_desc_auto_clear = true,
        .fixed_mclk = 0
    };

    i2s_pin_config_t pin_config = {
        .bck_io_num = I2S_SPK_BCLK,
        .ws_io_num = I2S_SPK_LRC,
        .data_out_num = I2S_SPK_DIN,
        .data_in_num = I2S_PIN_NO_CHANGE
    };

    i2s_driver_install(I2S_SPK_PORT, &i2s_config, 0, NULL);
    i2s_set_pin(I2S_SPK_PORT, &pin_config);
    i2s_zero_dma_buffer(I2S_SPK_PORT);
    
    Serial.println("[OK] Speaker initialized");
}

// ==================== WIFI CONNECTION ====================

void connectWiFi() {
    Serial.print("Connecting to WiFi");
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    
    int attempts = 0;
    while (WiFi.status() != WL_CONNECTED && attempts < 30) {
        delay(500);
        Serial.print(".");
        attempts++;
    }
    
    if (WiFi.status() == WL_CONNECTED) {
        Serial.println();
        Serial.print("[OK] Connected! IP: ");
        Serial.println(WiFi.localIP());
    } else {
        Serial.println();
        Serial.println("[ERROR] WiFi connection failed!");
    }
}

// ==================== AUDIO RECORDING ====================

void recordAudio() {
    Serial.println("[REC] Recording started...");
    
    audioSize = 0;
    size_t bytesRead = 0;
    uint8_t tempBuffer[BUFFER_SIZE];
    
    unsigned long startTime = millis();
    unsigned long maxTime = RECORD_SECONDS * 1000;
    
    // Record into buffer at offset 44 (leaving room for WAV header)
    // INMP441 outputs 32-bit samples, we convert to 16-bit
    while (digitalRead(BUTTON_PIN) == LOW && (millis() - startTime) < maxTime) {
        i2s_read(I2S_MIC_PORT, tempBuffer, BUFFER_SIZE, &bytesRead, portMAX_DELAY);
        
        // Convert 32-bit samples to 16-bit (take upper 16 bits)
        int32_t* samples32 = (int32_t*)tempBuffer;
        int numSamples = bytesRead / 4;  // 4 bytes per 32-bit sample
        int16_t samples16[numSamples];
        
        for (int i = 0; i < numSamples; i++) {
            samples16[i] = (int16_t)(samples32[i] >> 14);  // Shift to get 16-bit from 24-bit data
        }
        
        size_t converted_size = numSamples * 2;  // 2 bytes per 16-bit sample
        if (audioSize + converted_size < MAX_AUDIO_SIZE) {
            memcpy(audioBuffer + WAV_HEADER_SIZE + audioSize, samples16, converted_size);
            audioSize += converted_size;
        }
    }
    
    Serial.printf("[REC] Recorded %d bytes (%.1f seconds)\n", 
                  audioSize, (float)audioSize / (SAMPLE_RATE * 2));
    
    // Check audio level for debugging
    int16_t* samples = (int16_t*)(audioBuffer + WAV_HEADER_SIZE);
    int numSamples = audioSize / 2;
    int32_t maxVal = 0;
    
    for (int i = 0; i < numSamples; i++) {
        int32_t val = abs((int32_t)samples[i]);
        if (val > maxVal) maxVal = val;
    }
    Serial.printf("[REC] Max audio level: %d (of 32767)\n", maxVal);
}

// ==================== WAV HEADER ====================

void createWavHeader(uint8_t* header, size_t dataSize) {
    // RIFF header
    header[0] = 'R'; header[1] = 'I'; header[2] = 'F'; header[3] = 'F';
    uint32_t fileSize = dataSize + 36;
    header[4] = fileSize & 0xFF;
    header[5] = (fileSize >> 8) & 0xFF;
    header[6] = (fileSize >> 16) & 0xFF;
    header[7] = (fileSize >> 24) & 0xFF;
    
    // WAVE format
    header[8] = 'W'; header[9] = 'A'; header[10] = 'V'; header[11] = 'E';
    
    // fmt chunk
    header[12] = 'f'; header[13] = 'm'; header[14] = 't'; header[15] = ' ';
    header[16] = 16; header[17] = 0; header[18] = 0; header[19] = 0;  // Chunk size
    header[20] = 1; header[21] = 0;  // PCM format
    header[22] = 1; header[23] = 0;  // Mono
    
    // Sample rate (16000)
    header[24] = SAMPLE_RATE & 0xFF;
    header[25] = (SAMPLE_RATE >> 8) & 0xFF;
    header[26] = (SAMPLE_RATE >> 16) & 0xFF;
    header[27] = (SAMPLE_RATE >> 24) & 0xFF;
    
    // Byte rate (32000 = 16000 * 2)
    uint32_t byteRate = SAMPLE_RATE * 2;
    header[28] = byteRate & 0xFF;
    header[29] = (byteRate >> 8) & 0xFF;
    header[30] = (byteRate >> 16) & 0xFF;
    header[31] = (byteRate >> 24) & 0xFF;
    
    header[32] = 2; header[33] = 0;   // Block align
    header[34] = 16; header[35] = 0;  // Bits per sample
    
    // data chunk
    header[36] = 'd'; header[37] = 'a'; header[38] = 't'; header[39] = 'a';
    header[40] = dataSize & 0xFF;
    header[41] = (dataSize >> 8) & 0xFF;
    header[42] = (dataSize >> 16) & 0xFF;
    header[43] = (dataSize >> 24) & 0xFF;
}

// ==================== VOICE INTERACTION (SINGLE REQUEST) ====================

void processVoiceInteraction() {
    if (WiFi.status() != WL_CONNECTED) {
        Serial.println("[ERROR] WiFi not connected!");
        return;
    }
    
    Serial.println("[NET] Sending audio to server...");
    
    HTTPClient http;
    String url = String("http://") + SERVER_IP + ":" + SERVER_PORT + "/esp32/voice";
    
    http.begin(url);
    http.addHeader("Content-Type", "audio/wav");
    http.setTimeout(60000);  // 60 second timeout (STT + LLM + TTS takes time)
    
    // Write WAV header into first 44 bytes (audio data already at offset 44)
    createWavHeader(audioBuffer, audioSize);
    size_t wavSize = WAV_HEADER_SIZE + audioSize;
    
    // Send audio and get WAV response directly
    int httpCode = http.POST(audioBuffer, wavSize);
    
    if (httpCode == 200) {
        // Server returned audio directly - play it!
        int len = http.getSize();
        Serial.printf("[PLAY] Playing %d bytes of audio\n", len);
        
        WiFiClient* stream = http.getStreamPtr();
        uint8_t buffer[BUFFER_SIZE];
        size_t bytesWritten = 0;
        
        // Skip WAV header (first 44 bytes)
        int headerSkipped = 0;
        while (headerSkipped < 44 && stream->available()) {
            int toRead = min(44 - headerSkipped, (int)stream->available());
            stream->readBytes(buffer, toRead);
            headerSkipped += toRead;
        }
        
        // Play audio data through speaker
        while (stream->available()) {
            int bytesRead = stream->readBytes(buffer, BUFFER_SIZE);
            i2s_write(I2S_SPK_PORT, buffer, bytesRead, &bytesWritten, portMAX_DELAY);
        }
        
        Serial.println("[PLAY] Playback complete");
    } else {
        Serial.printf("[ERROR] HTTP error: %d\n", httpCode);
        String errorBody = http.getString();
        Serial.println("[ERROR] " + errorBody);
    }
    
    http.end();
}

// ==================== SETUP ====================

void setup() {
    Serial.begin(115200);
    delay(1000);
    
    Serial.println("\n========================================");
    Serial.println("   ESP32 Voice Assistant Client");
    Serial.println("========================================\n");
    
    // Allocate audio buffer (+44 bytes for WAV header, avoids second malloc)
    audioBuffer = (uint8_t*)malloc(MAX_AUDIO_SIZE + WAV_HEADER_SIZE);
    if (!audioBuffer) {
        Serial.println("[ERROR] Failed to allocate audio buffer!");
        while(1) delay(1000);
    }
    Serial.printf("[OK] Allocated %d bytes for audio buffer\n", MAX_AUDIO_SIZE + WAV_HEADER_SIZE);
    
    // Initialize button
    pinMode(BUTTON_PIN, INPUT_PULLUP);
    
    // Connect to WiFi
    connectWiFi();
    
    // Initialize I2S
    setupMicrophone();
    setupSpeaker();
    
    Serial.println("\n========================================");
    Serial.println("   Ready! Press BOOT button to speak");
    Serial.println("========================================\n");
}

// ==================== MAIN LOOP ====================

void loop() {
    // Check if button is pressed (active low)
    if (digitalRead(BUTTON_PIN) == LOW && !isRecording) {
        delay(50);  // Debounce
        if (digitalRead(BUTTON_PIN) == LOW) {
            isRecording = true;
            Serial.println("\n[BTN] Button pressed - Start speaking!");
            
            recordAudio();
            
            Serial.println("[BTN] Button released - Processing...");
            processVoiceInteraction();
            
            isRecording = false;
            Serial.println("[OK] Ready for next interaction\n");
        }
    }
    
    delay(10);
}
