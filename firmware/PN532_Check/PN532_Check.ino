#include <Wire.h>
#include <string.h>

// ESP32-S3, PN532 I2C polling. No IRQ or reset wire required.
constexpr uint8_t ADDR = 0x24;
bool ready = false;
bool readFrame(uint8_t *out, size_t n, unsigned timeout) {
  uint32_t t = millis();
  do {
    delay(12);
    size_t got = Wire.requestFrom(ADDR, n+1);
    int status = Wire.read();
    if (got == n+1 && status == 1) {
      for(size_t i=0;i<n;i++) out[i]=Wire.read();
      return true;
    }
    while(Wire.available()) Wire.read();
  } while(millis()-t < timeout);
  return false;
}
bool command(const uint8_t *cmd, size_t n, uint8_t *r, unsigned timeout=1200) {
  uint8_t len=n+1, sum=0xD4;
  uint8_t header[]={0,0,0xff,len,uint8_t(-len),0xd4};
  Wire.beginTransmission(ADDR);
  Wire.write(header,sizeof header);
  Wire.write(cmd,n);
  for(size_t i=0;i<n;i++) sum+=cmd[i];
  Wire.write(uint8_t(-sum)); Wire.write(uint8_t(0));
  if(Wire.endTransmission()!=0) return false;
  uint8_t ack[6], expected[]={0,0,0xff,0,0xff,0};
  if(!readFrame(ack,6,500) || memcmp(ack,expected,6)) return false;
  if(!readFrame(r,64,timeout)) return false;
  if(r[0] || r[1] || r[2]!=255 || r[3]<2 || r[3]>57 ||
     uint8_t(r[3]+r[4]) || r[5]!=0xd5 || r[6]!=cmd[0]+1) return false;
  sum=0;
  for(int i=5;i<=5+r[3];i++) sum+=r[i];
  return sum==0;
}
void setup(){
  Serial.begin(115200); delay(1800);
  Serial.println("PN532 test: SDA=8 SCL=9");
  if(!Wire.begin(8,9,100000)){Serial.println("I2C init failed");return;}
  Wire.setTimeOut(100);
  Wire.beginTransmission(ADDR);
  if(Wire.endTransmission()!=0){Serial.println("No ACK at 0x24");return;}
  Serial.println("I2C 0x24 ACK");
  uint8_t r[64];
  const uint8_t ver[]={0x02}, sam[]={0x14,1,0x14,0}, retries[]={0x32,5,0xff,1,2};
  if(!command(ver,sizeof ver,r) || r[3]<6 || r[7]!=0x32){Serial.println("PN532 firmware query failed");return;}
  Serial.printf("PN532 OK v%d.%d\n",r[8],r[9]);
  if(!command(sam,sizeof sam,r) || !command(retries,sizeof retries,r)){
    Serial.println("PN532 configuration failed");return;
  }
  ready=true; Serial.println("Tap a 13.56 MHz ISO14443A card");
}
void loop(){
  delay(200);
  if(!ready){Serial.println("Check wiring and switches, then power cycle");delay(3000);return;}
  const uint8_t poll[]={0x4a,1,0};
  uint8_t r[64];
  static uint8_t last[10], lastLen=0;
  if(!command(poll,sizeof poll,r,2500)){Serial.println("Read timeout or invalid response");ready=false;return;}
  if(r[3]<3 || !r[7]){lastLen=0;return;}
  if(r[3]<8) return;
  uint8_t n=r[12];
  if(n==0 || n>10 || r[3]<8+n) return;
  if(n==lastLen && !memcmp(last,r+13,n)) return;
  memcpy(last,r+13,n);lastLen=n;
  Serial.print("UID:");
  for(int i=0;i<n;i++) Serial.printf(" %02X",last[i]);
  Serial.println();
}
