#include <Servo.h>
#include <SoftwareSerial.h>

Servo paperServo;
Servo plasticServo;
Servo metalServo;
SoftwareSerial sim800lSerial(A3, A4);

const int PAPER_SERVO_PIN = 9;
const int PLASTIC_SERVO_PIN = 10;
const int METAL_SERVO_PIN = 11;

const int PAPER_TRIG_PIN = 2;
const int PAPER_ECHO_PIN = 3;
const int PLASTIC_TRIG_PIN = 4;
const int PLASTIC_ECHO_PIN = 5;
const int METAL_TRIG_PIN = 6;
const int METAL_ECHO_PIN = 7;

const int PAPER_LED_PIN = A0;
const int PLASTIC_LED_PIN = A1;
const int METAL_LED_PIN = A2;
const int SIM800L_RX_PIN = A3;
const int SIM800L_TX_PIN = A4;
const int SIM_STATUS_LED_PIN = 13;

const int SERVO_STOP = 90;
const int SERVO_CLOCKWISE = 180;
const int SERVO_COUNTERCLOCKWISE = 0;

const int SERVO_MIN_ANGLE = 0;
const int SERVO_MAX_ANGLE = 180;

const int PAPER_OPEN_SIGNAL = SERVO_CLOCKWISE;
const int PAPER_CLOSE_SIGNAL = SERVO_COUNTERCLOCKWISE;
const int PLASTIC_OPEN_SIGNAL = SERVO_COUNTERCLOCKWISE;
const int PLASTIC_CLOSE_SIGNAL = SERVO_CLOCKWISE;
const int METAL_OPEN_SIGNAL = SERVO_COUNTERCLOCKWISE;
const int METAL_CLOSE_SIGNAL = SERVO_CLOCKWISE;

const unsigned long SERVO_START_HOLD_MS = 500;
const unsigned long PAPER_OPEN_MS = 700;
const unsigned long PAPER_CLOSE_MS = 700;
const unsigned long PLASTIC_OPEN_MS = 700;
const unsigned long PLASTIC_CLOSE_MS = 700;
const unsigned long METAL_OPEN_MS = 700;
const unsigned long METAL_CLOSE_MS = 700;
const unsigned long BLINK_INTERVAL_MS = 400;
const unsigned long LEVEL_LOG_INTERVAL_MS = 2000;
const unsigned long SIM800L_BOOT_DELAY_MS = 10000;
const unsigned long NETWORK_CHECK_INTERVAL_MS = 10000;
const unsigned long SIM_READY_BLINK_INTERVAL_MS = 1200;
const unsigned long SIM_NOT_READY_BLINK_INTERVAL_MS = 250;
const unsigned long SMS_SEND_COOLDOWN_MS = 15000;
const int FULL_THRESHOLD_CM = 35;
const int MAX_SEQUENCE_TOKENS = 12;
const bool DEBUG_SERIAL = false;
const char DEFAULT_SEQUENCE_SPEC[] = "90,300,180,2000,90";
const char PHONE_NUMBER[] = "+639524635568";
const char DEFAULT_SMS_MESSAGE[] = "Manual SMS from Arduino Uno + SIM800L";
const char SYSTEM_READY_SMS_MESSAGE[] = "Trash classifier is online and Raspberry Pi is ready.";

String incomingLabel = "";
bool systemReady = false;
bool blinkState = false;
unsigned long lastBlinkToggle = 0;
bool paperFull = false;
bool plasticFull = false;
bool metalFull = false;
long paperDistanceCm = -1;
long plasticDistanceCm = -1;
long metalDistanceCm = -1;
bool lastLoggedPaperFull = false;
bool lastLoggedPlasticFull = false;
bool lastLoggedMetalFull = false;
bool hasLoggedLevels = false;
unsigned long lastLevelLogMs = 0;
bool networkReady = false;
unsigned long lastNetworkCheckMs = 0;
bool simStatusLedState = false;
unsigned long lastSimStatusBlinkMs = 0;
bool paperFullAlertSent = false;
bool plasticFullAlertSent = false;
bool metalFullAlertSent = false;
bool systemReadyAlertRequested = false;
bool systemReadyAlertSent = false;
bool paperFullPendingAlert = false;
bool plasticFullPendingAlert = false;
bool metalFullPendingAlert = false;
unsigned long lastSmsSentAt = 0;

#define DEBUG_PRINT(value) do { if (DEBUG_SERIAL) Serial.print(value); } while (0)
#define DEBUG_PRINTLN(value) do { if (DEBUG_SERIAL) Serial.println(value); } while (0)
#define DEBUG_WRITE(value) do { if (DEBUG_SERIAL) Serial.write(value); } while (0)

void initializeUltrasonic(int trigPin, int echoPin) {
  pinMode(trigPin, OUTPUT);
  pinMode(echoPin, INPUT);
  digitalWrite(trigPin, LOW);
}

void initializeLed(int ledPin) {
  pinMode(ledPin, OUTPUT);
  digitalWrite(ledPin, HIGH);
}

void initializeSimStatusLed() {
  pinMode(SIM_STATUS_LED_PIN, OUTPUT);
  digitalWrite(SIM_STATUS_LED_PIN, LOW);
}

void initializeServo(Servo& servo, int pin) {
  servo.attach(pin);
  delay(150);
  servo.write(SERVO_STOP);
  delay(500);
  servo.detach();
}

bool isValidServoAngle(long angle) {
  return angle >= SERVO_MIN_ANGLE && angle <= SERVO_MAX_ANGLE;
}

bool resolveServoTarget(const String& target, Servo*& servo, int& pin) {
  if (target == "paper") {
    servo = &paperServo;
    pin = PAPER_SERVO_PIN;
    return true;
  }
  if (target == "plastic") {
    servo = &plasticServo;
    pin = PLASTIC_SERVO_PIN;
    return true;
  }
  if (target == "metal") {
    servo = &metalServo;
    pin = METAL_SERVO_PIN;
    return true;
  }
  return false;
}

bool runCustomServoSequence(Servo& servo, int pin, const String& sequenceSpec) {
  long values[MAX_SEQUENCE_TOKENS];
  int valueCount = 0;
  int startIndex = 0;

  while (startIndex <= sequenceSpec.length() && valueCount < MAX_SEQUENCE_TOKENS) {
    int commaIndex = sequenceSpec.indexOf(',', startIndex);
    String token;

    if (commaIndex == -1) {
      token = sequenceSpec.substring(startIndex);
      startIndex = sequenceSpec.length() + 1;
    } else {
      token = sequenceSpec.substring(startIndex, commaIndex);
      startIndex = commaIndex + 1;
    }

    token.trim();
    if (token.length() == 0) {
      continue;
    }

    values[valueCount++] = token.toInt();
  }

  if (valueCount == 0 || valueCount % 2 == 0) {
    Serial.println("SEQUENCE:error:format");
    return false;
  }

  servo.attach(pin);
  delay(150);

  for (int index = 0; index < valueCount; index += 2) {
    long angle = values[index];
    if (!isValidServoAngle(angle)) {
      Serial.println("SEQUENCE:error:angle");
      servo.detach();
      return false;
    }

    servo.write((int)angle);

    if (index + 1 < valueCount) {
      long waitMs = values[index + 1];
      if (waitMs < 0) {
        Serial.println("SEQUENCE:error:delay");
        servo.detach();
        return false;
      }
      delay((unsigned long)waitMs);
    }
  }

  delay(300);
  servo.detach();
  Serial.println("SEQUENCE:done");
  return true;
}

long readDistanceCm(int trigPin, int echoPin) {
  digitalWrite(trigPin, LOW);
  delayMicroseconds(2);
  digitalWrite(trigPin, HIGH);
  delayMicroseconds(10);
  digitalWrite(trigPin, LOW);

  long duration = pulseIn(echoPin, HIGH, 30000);
  if (duration == 0) {
    return -1;
  }

  return duration / 58;
}

void updateFullStates() {
  paperDistanceCm = readDistanceCm(PAPER_TRIG_PIN, PAPER_ECHO_PIN);
  plasticDistanceCm = readDistanceCm(PLASTIC_TRIG_PIN, PLASTIC_ECHO_PIN);
  metalDistanceCm = readDistanceCm(METAL_TRIG_PIN, METAL_ECHO_PIN);

  paperFull = paperDistanceCm > 0 && paperDistanceCm <= FULL_THRESHOLD_CM;
  plasticFull = plasticDistanceCm > 0 && plasticDistanceCm <= FULL_THRESHOLD_CM;
  metalFull = metalDistanceCm > 0 && metalDistanceCm <= FULL_THRESHOLD_CM;
}

void printLevelReading(const char* material, long distanceCm, bool isMaterialFull) {
  Serial.print("LEVEL:");
  Serial.print(material);
  Serial.print(":");

  if (distanceCm < 0) {
    Serial.print("no-read");
  } else {
    Serial.print(distanceCm);
    Serial.print("cm");
  }

  Serial.print(":");
  Serial.println(isMaterialFull ? "full" : "clear");
}

void logLevelStates() {
  if (!DEBUG_SERIAL) {
    return;
  }

  unsigned long now = millis();
  bool stateChanged =
    !hasLoggedLevels ||
    paperFull != lastLoggedPaperFull ||
    plasticFull != lastLoggedPlasticFull ||
    metalFull != lastLoggedMetalFull;

  if (!stateChanged && now - lastLevelLogMs < LEVEL_LOG_INTERVAL_MS) {
    return;
  }

  printLevelReading("paper", paperDistanceCm, paperFull);
  printLevelReading("plastic", plasticDistanceCm, plasticFull);
  printLevelReading("metal", metalDistanceCm, metalFull);

  lastLoggedPaperFull = paperFull;
  lastLoggedPlasticFull = plasticFull;
  lastLoggedMetalFull = metalFull;
  hasLoggedLevels = true;
  lastLevelLogMs = now;
}

void initializeSim800l() {
  sim800lSerial.begin(9600);
  DEBUG_PRINTLN("SIM800L:booting");
  delay(SIM800L_BOOT_DELAY_MS);

  sim800lSerial.println("AT");
  delay(1000);
  sim800lSerial.println("ATE0");
  delay(300);
  sim800lSerial.println("AT+CMGF=1");
  delay(300);

  while (sim800lSerial.available() > 0) {
    DEBUG_WRITE(sim800lSerial.read());
  }

  DEBUG_PRINTLN("SIM800L:ready");
  DEBUG_PRINTLN("SIM800L:commands:send or sms:<message>");
}

void readSimResponse() {
  while (sim800lSerial.available() > 0) {
    DEBUG_WRITE(sim800lSerial.read());
  }
}

void checkNetwork() {
  unsigned long now = millis();
  if (now - lastNetworkCheckMs < NETWORK_CHECK_INTERVAL_MS) {
    return;
  }

  lastNetworkCheckMs = now;
  sim800lSerial.println("AT+CREG?");
  delay(1000);

  String response = "";
  while (sim800lSerial.available() > 0) {
    char incomingChar = (char)sim800lSerial.read();
    response += incomingChar;
    DEBUG_WRITE(incomingChar);
  }

  bool previousNetworkReady = networkReady;
  networkReady =
    response.indexOf("+CREG: 0,1") != -1 ||
    response.indexOf("+CREG: 0,5") != -1;

  if (DEBUG_SERIAL && (networkReady != previousNetworkReady || response.length() > 0)) {
    Serial.println(networkReady ? "NETWORK:ready" : "NETWORK:not-ready");
  }
}

void sendSMS(const String& message) {
  if (!networkReady) {
    Serial.println("SMS:error:no-network");
    return;
  }

  Serial.println("SMS:sending");
  sim800lSerial.print("AT+CMGS=\"");
  sim800lSerial.print(PHONE_NUMBER);
  sim800lSerial.println("\"");
  delay(1000);
  sim800lSerial.print(message);
  delay(500);
  sim800lSerial.write(26);
  Serial.println("SMS:sent-command");
  lastSmsSentAt = millis();
}

void updatePendingFullAlert(bool isMaterialFull, bool& alertSent, bool& pendingAlert) {
  if (!isMaterialFull) {
    alertSent = false;
    pendingAlert = false;
    return;
  }

  if (!alertSent) {
    pendingAlert = true;
  }
}

bool canSendSmsNow() {
  if (!networkReady) {
    return false;
  }

  return millis() - lastSmsSentAt >= SMS_SEND_COOLDOWN_MS;
}

void processPendingFullAlert(
  const char* material,
  bool& pendingAlert,
  bool& alertSent
) {
  if (!pendingAlert) {
    return;
  }

  if (!canSendSmsNow()) {
    DEBUG_PRINT("SMS:pending:wait:");
    DEBUG_PRINTLN(material);
    return;
  }

  String message = "Alert: ";
  message += material;
  message += " bin is full.";
  sendSMS(message);
  pendingAlert = false;
  alertSent = true;
}

void processFullAlerts() {
  updatePendingFullAlert(paperFull, paperFullAlertSent, paperFullPendingAlert);
  updatePendingFullAlert(plasticFull, plasticFullAlertSent, plasticFullPendingAlert);
  updatePendingFullAlert(metalFull, metalFullAlertSent, metalFullPendingAlert);

  if (paperFullPendingAlert) {
    processPendingFullAlert("paper", paperFullPendingAlert, paperFullAlertSent);
    return;
  }

  if (plasticFullPendingAlert) {
    processPendingFullAlert("plastic", plasticFullPendingAlert, plasticFullAlertSent);
    return;
  }

  if (metalFullPendingAlert) {
    processPendingFullAlert("metal", metalFullPendingAlert, metalFullAlertSent);
  }
}

void processSystemReadyAlert() {
  if (!systemReadyAlertRequested || systemReadyAlertSent) {
    return;
  }

  if (!canSendSmsNow()) {
    DEBUG_PRINTLN("SMS:pending:wait:system-ready");
    return;
  }

  sendSMS(SYSTEM_READY_SMS_MESSAGE);
  systemReadyAlertSent = true;
}

void updateSimStatusLed() {
  unsigned long now = millis();
  unsigned long blinkInterval = networkReady
    ? SIM_READY_BLINK_INTERVAL_MS
    : SIM_NOT_READY_BLINK_INTERVAL_MS;

  if (now - lastSimStatusBlinkMs >= blinkInterval) {
    simStatusLedState = !simStatusLedState;
    lastSimStatusBlinkMs = now;
    digitalWrite(SIM_STATUS_LED_PIN, simStatusLedState ? HIGH : LOW);
  }
}

void updateStatusLeds() {
  if (!systemReady) {
    digitalWrite(PAPER_LED_PIN, HIGH);
    digitalWrite(PLASTIC_LED_PIN, HIGH);
    digitalWrite(METAL_LED_PIN, HIGH);
    return;
  }

  unsigned long now = millis();
  if (now - lastBlinkToggle >= BLINK_INTERVAL_MS) {
    blinkState = !blinkState;
    lastBlinkToggle = now;
  }

  digitalWrite(PAPER_LED_PIN, paperFull && blinkState ? HIGH : LOW);
  digitalWrite(PLASTIC_LED_PIN, plasticFull && blinkState ? HIGH : LOW);
  digitalWrite(METAL_LED_PIN, metalFull && blinkState ? HIGH : LOW);
}

void processIncomingSerial() {
  while (Serial.available() > 0) {
    char incomingChar = Serial.read();

    if (incomingChar == '\n') {
      incomingLabel.trim();
      incomingLabel.toLowerCase();

      if (incomingLabel.length() > 0) {
        moveServoForLabel(incomingLabel);
      }

      incomingLabel = "";
    } else if (incomingChar != '\r') {
      incomingLabel += incomingChar;
    }
  }
}

void moveServoForLabel(const String& label) {
  if (label.indexOf("seq:") == 0) {
    int separatorIndex = label.indexOf(':', 4);
    if (separatorIndex == -1) {
      Serial.println("SEQUENCE:error:target");
      return;
    }

    String target = label.substring(4, separatorIndex);
    String sequenceSpec = label.substring(separatorIndex + 1);
    Servo* targetServo = nullptr;
    int targetPin = -1;

    target.trim();
    sequenceSpec.trim();

    if (!resolveServoTarget(target, targetServo, targetPin)) {
      Serial.println("SEQUENCE:error:target");
      return;
    }

    runCustomServoSequence(*targetServo, targetPin, sequenceSpec);
    return;
  }

  if (label == "send") {
    sendSMS(DEFAULT_SMS_MESSAGE);
    return;
  }

  if (label.indexOf("sms:") == 0) {
    String smsMessage = label.substring(4);
    smsMessage.trim();

    if (smsMessage.length() == 0) {
      Serial.println("SMS:error:empty-message");
      return;
    }

    sendSMS(smsMessage);
    return;
  }

  if (label == "ready") {
    systemReady = true;
    systemReadyAlertRequested = true;
    Serial.println("SYSTEM:ready");
  } else if (label == "paper") {
    if (!systemReady) {
      systemReady = true;
      Serial.println("SYSTEM:ready:auto");
    }
    if (paperFull) {
      Serial.println("FULL:paper");
      return;
    }
    Serial.println("SORTING:paper");
    runCustomServoSequence(paperServo, PAPER_SERVO_PIN, DEFAULT_SEQUENCE_SPEC);
  } else if (label == "plastic") {
    if (!systemReady) {
      systemReady = true;
      Serial.println("SYSTEM:ready:auto");
    }
    if (plasticFull) {
      Serial.println("FULL:plastic");
      return;
    }
    Serial.println("SORTING:plastic");
    runCustomServoSequence(plasticServo, PLASTIC_SERVO_PIN, DEFAULT_SEQUENCE_SPEC);
  } else if (label == "metal") {
    if (!systemReady) {
      systemReady = true;
      Serial.println("SYSTEM:ready:auto");
    }
    if (metalFull) {
      Serial.println("FULL:metal");
      return;
    }
    Serial.println("SORTING:metal");
    runCustomServoSequence(metalServo, METAL_SERVO_PIN, DEFAULT_SEQUENCE_SPEC);
  } else {
    Serial.print("UNKNOWN:");
    Serial.println(label);
  }
}

void setup() {
  Serial.begin(9600);
  Serial.println("SYSTEM:boot");
  initializeUltrasonic(PAPER_TRIG_PIN, PAPER_ECHO_PIN);
  initializeUltrasonic(PLASTIC_TRIG_PIN, PLASTIC_ECHO_PIN);
  initializeUltrasonic(METAL_TRIG_PIN, METAL_ECHO_PIN);
  initializeLed(PAPER_LED_PIN);
  initializeLed(PLASTIC_LED_PIN);
  initializeLed(METAL_LED_PIN);
  initializeSimStatusLed();
  initializeServo(paperServo, PAPER_SERVO_PIN);
  initializeServo(plasticServo, PLASTIC_SERVO_PIN);
  initializeServo(metalServo, METAL_SERVO_PIN);
  initializeSim800l();
}

void loop() {
  processIncomingSerial();
  updateFullStates();
  logLevelStates();
  updateStatusLeds();
  checkNetwork();
  readSimResponse();
  updateSimStatusLed();
  processFullAlerts();
  processSystemReadyAlert();
  processIncomingSerial();
}
