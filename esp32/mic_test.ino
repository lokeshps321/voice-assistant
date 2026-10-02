/*
 * INMP441 Microphone Diagnostic Test
 * 
 * Upload this sketch to test if the mic is working.
 * Open Serial Monitor at 115200 baud.
 * It will automatically test different I2S configs.
 * 
 * WIRING (verify these connections!):
 *   INMP441  ->  ESP32
 *   VDD      ->  3.3V
 *   GND      ->  GND
 *   L/R      ->  GND (for left channel)
 *   WS       ->  GPIO 15
 *   SCK      ->  GPIO 14
 *   SD       ->  GPIO 32
 */

#include <driver/i2s.h>

// Pin definitions - CHANGE THESE to match your wiring
#define MIC_WS   15   // Word Select (was 12, but GPIO12 is a strapping pin!)
#define MIC_SCK  14   // Serial Clock
#define MIC_SD   32   // Serial Data

#define I2S_PORT I2S_NUM_0
#define SAMPLE_RATE 16000
#define BUFFER_SIZE 512

void testConfig(const char* name, i2s_bits_per_sample_t bits, i2s_channel_fmt_t channel) {
    // Uninstall previous driver
    i2s_driver_uninstall(I2S_PORT);
    delay(100);
    
    i2s_config_t config = {
        .mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_RX),
        .sample_rate = SAMPLE_RATE,
        .bits_per_sample = bits,
        .channel_format = channel,
        .communication_format = I2S_COMM_FORMAT_STAND_I2S,
        .intr_alloc_flags = ESP_INTR_FLAG_LEVEL1,
        .dma_buf_count = 4,
        .dma_buf_len = BUFFER_SIZE,
        .use_apll = false,
        .tx_desc_auto_clear = false,
        .fixed_mclk = 0
    };
    
    i2s_pin_config_t pins = {
        .bck_io_num = MIC_SCK,
        .ws_io_num = MIC_WS,
        .data_out_num = I2S_PIN_NO_CHANGE,
        .data_in_num = MIC_SD
    };
    
    esp_err_t err = i2s_driver_install(I2S_PORT, &config, 0, NULL);
    if (err != ESP_OK) {
        Serial.printf("  [FAIL] Driver install failed: %d\n", err);
        return;
    }
    
    i2s_set_pin(I2S_PORT, &pins);
    i2s_zero_dma_buffer(I2S_PORT);
    delay(500);  // Let mic stabilize
    
    // Read and discard first buffer (often noisy)
    uint8_t dummy[BUFFER_SIZE];
    size_t bytesRead;
    i2s_read(I2S_PORT, dummy, BUFFER_SIZE, &bytesRead, portMAX_DELAY);
    
    // Read 5 buffers and check for non-zero data
    Serial.printf("\n=== Testing: %s ===\n", name);
    Serial.printf("  Pins: WS=%d, SCK=%d, SD=%d\n", MIC_WS, MIC_SCK, MIC_SD);
    
    int totalNonZero = 0;
    int32_t maxVal = 0;
    int32_t minVal = 0;
    
    for (int round = 0; round < 5; round++) {
        uint8_t buffer[BUFFER_SIZE];
        i2s_read(I2S_PORT, buffer, BUFFER_SIZE, &bytesRead, portMAX_DELAY);
        
        int nonZero = 0;
        
        if (bits == I2S_BITS_PER_SAMPLE_32BIT) {
            int32_t* samples = (int32_t*)buffer;
            int count = bytesRead / 4;
            for (int i = 0; i < count; i++) {
                if (samples[i] != 0) nonZero++;
                if (samples[i] > maxVal) maxVal = samples[i];
                if (samples[i] < minVal) minVal = samples[i];
            }
            // Print first 10 raw samples
            if (round == 0) {
                Serial.print("  Raw samples: ");
                for (int i = 0; i < min(10, count); i++) {
                    Serial.printf("%d ", samples[i]);
                }
                Serial.println();
            }
        } else {
            int16_t* samples = (int16_t*)buffer;
            int count = bytesRead / 2;
            for (int i = 0; i < count; i++) {
                if (samples[i] != 0) nonZero++;
                if (samples[i] > maxVal) maxVal = samples[i];
                if (samples[i] < minVal) minVal = samples[i];
            }
            if (round == 0) {
                Serial.print("  Raw samples: ");
                for (int i = 0; i < min(10, count); i++) {
                    Serial.printf("%d ", samples[i]);
                }
                Serial.println();
            }
        }
        
        totalNonZero += nonZero;
    }
    
    Serial.printf("  Non-zero samples: %d\n", totalNonZero);
    Serial.printf("  Value range: %d to %d\n", minVal, maxVal);
    
    if (totalNonZero > 0) {
        Serial.println("  >>> MIC IS WORKING with this config! <<<");
    } else {
        Serial.println("  >>> All zeros - mic NOT working with this config");
    }
}

void setup() {
    Serial.begin(115200);
    delay(2000);
    
    Serial.println("\n============================================");
    Serial.println("   INMP441 Microphone Diagnostic Test");
    Serial.println("============================================");
    Serial.printf("Pins: WS=%d, SCK=%d, SD=%d\n", MIC_WS, MIC_SCK, MIC_SD);
    Serial.println("Make some noise near the mic during the test!\n");
    
    // Test 1: 32-bit, Left channel (L/R=GND should use this)
    testConfig("32-bit LEFT channel", I2S_BITS_PER_SAMPLE_32BIT, I2S_CHANNEL_FMT_ONLY_LEFT);
    
    // Test 2: 32-bit, Right channel
    testConfig("32-bit RIGHT channel", I2S_BITS_PER_SAMPLE_32BIT, I2S_CHANNEL_FMT_ONLY_RIGHT);
    
    // Test 3: 16-bit, Left channel
    testConfig("16-bit LEFT channel", I2S_BITS_PER_SAMPLE_16BIT, I2S_CHANNEL_FMT_ONLY_LEFT);
    
    // Test 4: 16-bit, Right channel
    testConfig("16-bit RIGHT channel", I2S_BITS_PER_SAMPLE_16BIT, I2S_CHANNEL_FMT_ONLY_RIGHT);
    
    // Test 5: 32-bit, Both channels
    testConfig("32-bit BOTH channels", I2S_BITS_PER_SAMPLE_32BIT, I2S_CHANNEL_FMT_RIGHT_LEFT);
    
    Serial.println("\n============================================");
    Serial.println("   Test Complete!");
    Serial.println("============================================");
    Serial.println("\nIf ALL tests show 'All zeros':");
    Serial.println("  1. Check INMP441 VDD is connected to 3.3V (NOT 5V)");
    Serial.println("  2. Check GND is connected");
    Serial.println("  3. Verify SD pin goes to GPIO 32");
    Serial.println("  4. Verify SCK pin goes to GPIO 14");
    Serial.println("  5. Try changing WS to GPIO 15 (GPIO 12 is a strapping pin!)");
    Serial.println("  6. Try a different INMP441 module (might be defective)");
}

void loop() {
    delay(1000);
}
