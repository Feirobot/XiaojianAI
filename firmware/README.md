# ESP32-S3 固件归档

上游：https://github.com/78/xiaozhi-esp32 ，固定基准 49ac8a6da399f27a9546d4f73640b7f86c24bac6（2.2.6）。
差异包含 ESP-IDF 板型配置、PN532 I²C 读卡、语音提示、WebSocket 角色更新。
刷卡 UID 用于原型角色映射，不是防伪签名。

## 版本选择

- xiaojian-esp32-v2.2.6.patch 是 V6 基线。xiaojian-v7.patch 和 xiaojian-v7.1.patch 是唤醒排查期间的实验版本，V7.1 对应本次同步时的本地源码。
- 三份补丁都基于上面的同一个提交，任选一份，不能依次叠加。以下以 V6 为例。
- [独立读卡测试](PN532_Check/PN532_Check.ino) 是 Arduino 草图。烧录它会替换当前应用，请先备份并检查引脚。
- [三轮唤醒记录](../docs/wakeup-tests.md) 使用了单独的 MultiNet 6 中文资源。服务端 wakewords.py 中的 mn5q8_cn 与该测试资源不同，不能用实验补丁的版本号推断板上模型。

## 恢复

1. 在独立上游工作副本切到上述 commit，执行 git apply /path/to/xiaojian-esp32-v2.2.6.patch。
2. 把 assets 下六段 Ogg 提示音复制到 main/assets/locales/zh-CN/。
3. 把 private_cards.h.example 复制为 main/boards/bread-compact-wifi-lcd/private_cards.h。默认两项为空，不会匹配真实卡。需要离线回退时只在本地填两张授权测试卡的 UID，不要提交。
4. 在本地配置自己的设备 OTA 服务地址，归档的 .invalid 占位值不联网。使用适配 ESP32-S3 的 ESP-IDF 工具链和 sdkconfig.xj 构建。烧录前应核对板型与分区表。

本次核验了补丁对固定上游基准的可应用性。不包含 SDK、模型、成品镜像和真机烧录，不替代整机验收。
