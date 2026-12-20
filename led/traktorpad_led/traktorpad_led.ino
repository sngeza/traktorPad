// TraktorPad LED panel: shows frames drawn by traktorpad.py on a WS2812B matrix.
//
//   python3 server/traktorpad.py --led auto
//
// The Mac does all the drawing while music plays. This sketch receives frames
// over USB serial and pushes them to the LEDs:
//
//   0xAA 0x55 <brightness> <NUM_LEDS * 3 bytes RGB, in strip order>
//
// and answers 'K' once a frame is on the LEDs. The Mac waits for that 'K'
// before it sends the next frame, so no byte arrives while show() has
// interrupts off (that would lose data on a Nano's UART).
//
// When no frame has arrived for IDLE_MS (nothing playing, the server stopped,
// USB unplugged, or just powered up) the board plays its own screensaver: a
// slow rainbow plasma over the whole panel, at about half the perceived
// brightness of the music display. The brightness the Mac last sent is kept
// in EEPROM, so the screensaver matches it even after a power cycle.
//
// Boards: a 5V Pro Micro / Leonardo (ATmega32U4, native USB, no level shifter),
// an Arduino Nano/Uno, or an ESP32 (3.3V data: add a 74AHCT125 level shifter if
// the first LED misbehaves). Needs the FastLED library.
//
// Wiring: 5V supply (3-4 A) straight to the panel, 1000 uF across it, 330 ohm
// in the data line, and the panel's ground joined to the board's ground. To run
// the screensaver without USB, also take the supply's +5V to the board's 5V pin.

#include <FastLED.h>
#include <EEPROM.h>

#ifndef DATA_PIN
#define DATA_PIN     6          // Pro Micro / Nano: D6.  ESP32: e.g. 16
#endif
#define WIDTH        32
#define HEIGHT       8
#define NUM_LEDS     (WIDTH * HEIGHT)
#define MAX_MILLIAMPS 2500      // FastLED dims frames that would draw more
#define BAUD         1000000    // ignored by native-USB boards

// LED order, as --led-layout on the Mac: 1 = serpentine-columns (zig-zag by
// column, the default), 0 = columns. Only the screensaver needs it.
#define SERPENTINE   1

#define IDLE_MS      2000       // no frame for this long: screensaver
#define QUIET_MS     200        // and no byte for this long (see loop())
#define SAVER_LEVEL  140        // pixel level; a full spectrum bar is 255
#define DEFAULT_BRIGHTNESS 15   // the Mac's default (--led-brightness 0.06)
#define EEPROM_ADDR  0

CRGB leds[NUM_LEDS];

enum { WAIT_SYNC1, WAIT_SYNC2, WAIT_BRIGHTNESS, READ_PIXELS } state = WAIT_SYNC1;
uint16_t received = 0;
uint8_t frameBrightness = DEFAULT_BRIGHTNESS;
uint8_t savedBrightness = DEFAULT_BRIGHTNESS;
uint32_t lastByte = 0;
uint32_t lastFrame = 0;
uint32_t lastSaver = 0;
uint32_t saverStarted = 0;
bool saverOn = false;
bool everFramed = false;

uint16_t xy(uint8_t x, uint8_t y) {
  if (SERPENTINE && (x & 1)) return x * HEIGHT + (HEIGHT - 1 - y);
  return x * HEIGHT + y;
}

void saveBrightness(uint8_t b) {
  if (b == savedBrightness) return;
  savedBrightness = b;
#if defined(ARDUINO_ARCH_ESP32)
  EEPROM.write(EEPROM_ADDR, b);
  EEPROM.commit();
#else
  EEPROM.update(EEPROM_ADDR, b);
#endif
}

void setup() {
#if defined(ARDUINO_ARCH_ESP32)
  EEPROM.begin(4);
#endif
  uint8_t stored = EEPROM.read(EEPROM_ADDR);
  if (stored != 0 && stored != 0xFF) savedBrightness = stored;

  FastLED.addLeds<WS2812B, DATA_PIN, GRB>(leds, NUM_LEDS);
  FastLED.setMaxPowerInVoltsAndMilliamps(5, MAX_MILLIAMPS);
  FastLED.setBrightness(savedBrightness);
  FastLED.clear(true);
  Serial.begin(BAUD);
}

// A phase that advances `perSecond` steps a second (256 steps = one turn).
static inline uint8_t phase(uint32_t ms, uint16_t perSecond) {
  return (uint8_t)((ms * perSecond) / 1000);
}

// The same plasma as before on the Mac: two wandering centres sending out rings,
// two travelling waves, and the whole palette slowly turning.
void drawPlasma(uint32_t now, uint8_t mix) {
  // Centres in quarter pixels.
  int16_t cx1 = WIDTH * 2 + ((int16_t)cos8(phase(now, 5)) - 128) * 45 / 128;
  int16_t cy1 = HEIGHT * 2 + ((int16_t)sin8(phase(now, 9)) - 128) * 19 / 128;
  int16_t cx2 = WIDTH * 2 + ((int16_t)sin8(phase(now, 4) + 41) - 128) * 51 / 128;
  int16_t cy2 = HEIGHT * 2 + ((int16_t)cos8(phase(now, 7)) - 128) * 16 / 128;
  uint8_t t1 = phase(now, 13);
  uint8_t t2 = phase(now, 11);
  uint8_t t3 = phase(now, 20);
  uint8_t t4 = phase(now, 16);
  uint8_t drift = phase(now, 5);

  for (uint8_t x = 0; x < WIDTH; x++) {
    uint8_t waveX = sin8(x * 9 + t1);
    for (uint8_t y = 0; y < HEIGHT; y++) {
      int16_t dx1 = x * 4 - cx1, dy1 = y * 4 - cy1;
      int16_t dx2 = x * 4 - cx2, dy2 = y * 4 - cy2;
      uint16_t d1 = sqrt16((uint16_t)min(65535L, (long)dx1 * dx1 + (long)dy1 * dy1));
      uint16_t d2 = sqrt16((uint16_t)min(65535L, (long)dx2 * dx2 + (long)dy2 * dy2));
      uint16_t v = waveX;
      v += sin8(x * 5 + y * 18 - t2);
      v += sin8((uint8_t)(d1 * 17 / 4) - t3);
      v += sin8((uint8_t)(d2 * 13 / 4) + t4);
      // v is 0..1020: the panel shows about two thirds of the wheel at once.
      CRGB c = CHSV((uint8_t)(v / 6) + drift, 255, SAVER_LEVEL);
      CRGB &led = leds[xy(x, y)];
      if (mix >= 255) led = c;
      else nblend(led, c, mix);
    }
  }
}

void screensaver(uint32_t now) {
  if (now - lastSaver < 33) return;           // ~30 fps
  lastSaver = now;
  if (!saverOn) {
    saverOn = true;
    saverStarted = now;
  }
  // Fade in from whatever was on the panel over about 1.5 s; at power-up there
  // is nothing to fade from, so start at once.
  uint32_t elapsed = now - saverStarted;
  uint8_t mix = everFramed ? (uint8_t)min(255UL, 6 + elapsed / 6) : 255;
  drawPlasma(now, mix);
  FastLED.setBrightness(savedBrightness);
  FastLED.show();
}

void loop() {
  uint32_t now = millis();

  // A frame that stopped half way through is dropped.
  if (state != WAIT_SYNC1 && now - lastByte > 50) state = WAIT_SYNC1;

  while (Serial.available() > 0) {
    uint8_t b = Serial.read();
    lastByte = now;
    switch (state) {
      case WAIT_SYNC1:
        if (b == 0xAA) state = WAIT_SYNC2;
        break;
      case WAIT_SYNC2:
        state = (b == 0x55) ? WAIT_BRIGHTNESS : (b == 0xAA ? WAIT_SYNC2 : WAIT_SYNC1);
        break;
      case WAIT_BRIGHTNESS:
        frameBrightness = b;
        received = 0;
        state = READ_PIXELS;
        break;
      case READ_PIXELS:
        ((uint8_t *)leds)[received++] = b;
        if (received == NUM_LEDS * 3) {
          FastLED.setBrightness(frameBrightness);
          FastLED.show();
          saveBrightness(frameBrightness);    // before the 'K': the Mac is waiting
          Serial.write('K');
          lastFrame = millis();
          everFramed = true;
          saverOn = false;
          state = WAIT_SYNC1;
        }
        break;
    }
  }

  // The screensaver's show() would garble bytes arriving meanwhile, so it also
  // waits for the line to be quiet. When the Mac starts sending again, its first
  // frame may be lost; it sends another 0.1 s later.
  if (now - lastFrame > IDLE_MS && now - lastByte > QUIET_MS) screensaver(now);
}
