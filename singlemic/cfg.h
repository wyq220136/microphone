#ifndef SINGLEMIC_CFG_H_
#define SINGLEMIC_CFG_H_

#include <driver/i2s.h>
#include <freertos/FreeRTOS.h>
#include <stddef.h>
#include <stdint.h>

// 音频输入：0=真实I2S麦克风采样（默认）；1=固定PCM24循环隔离测试。
// 测试模式不初始化/读取I2S、不执行麦克风DSP；按键、压缩、CRC和蓝牙保持原流程。
#ifndef SINGLEMIC_FIXED_PCM_TEST
#define SINGLEMIC_FIXED_PCM_TEST 0
#endif
#if SINGLEMIC_FIXED_PCM_TEST != 0 && SINGLEMIC_FIXED_PCM_TEST != 1
#error "SINGLEMIC_FIXED_PCM_TEST must be 0 or 1"
#endif

// 编码隔离测试：0=直接发送原始PCM24；1=Huffman压缩，变大时回退PCM24。
// 当前关闭Huffman；仅改变编码，不改变采样、DSP、包头或CRC。
#ifndef SINGLEMIC_ENABLE_HUFFMAN
#define SINGLEMIC_ENABLE_HUFFMAN 0
#endif
#if SINGLEMIC_ENABLE_HUFFMAN != 0 && SINGLEMIC_ENABLE_HUFFMAN != 1
#error "SINGLEMIC_ENABLE_HUFFMAN must be 0 or 1"
#endif

// 发送前因果均衡器：0=旁路；1=双二阶 IIR（默认，计算量小）；
// 2=257 点最小相位 FIR；3=513 点最小相位 FIR；4=513 点线性相位 FIR。
// IIR/FIR 是同一目标频响的替代实现，只选择一种，不串联重复增强。
// 可直接改此值，或用编译参数 -DSINGLEMIC_CAUSAL_EQ_MODE=2 覆盖。
#ifndef SINGLEMIC_CAUSAL_EQ_MODE
#define SINGLEMIC_CAUSAL_EQ_MODE 1
#endif
#if SINGLEMIC_CAUSAL_EQ_MODE < 0 || SINGLEMIC_CAUSAL_EQ_MODE > 4
#error "SINGLEMIC_CAUSAL_EQ_MODE must be 0..4"
#endif

// 上位机 tonal_v4 试听版的追加因果 IIR，默认启用。
// 独立于原均衡模式；设为 0 可恢复加入 v4 前的处理链。
#ifndef SINGLEMIC_ENABLE_TONAL_V4
#define SINGLEMIC_ENABLE_TONAL_V4 1
#endif
#if SINGLEMIC_ENABLE_TONAL_V4 != 0 && SINGLEMIC_ENABLE_TONAL_V4 != 1
#error "SINGLEMIC_ENABLE_TONAL_V4 must be 0 or 1"
#endif

namespace I2SConfig {
// 板载另一组麦克风：SCK/BCLK=GPIO5，WS=GPIO18，DATA=GPIO19。
constexpr int BCLK_PIN = 17;
constexpr int WS_PIN = 18;
constexpr int DATA_PIN = 19;
constexpr i2s_port_t PORT = I2S_NUM_1;
constexpr uint32_t CAPTURE_SAMPLE_RATE = 16000;
constexpr size_t DMA_BUF_COUNT = 8;
constexpr size_t DMA_BUF_LENGTH = 256;
// Bound a stalled DMA read without being shorter than one normal DMA period.
constexpr uint32_t READ_TIMEOUT_MS = 25;
}

namespace IOConfig {
constexpr int USER_KEY_1 = 14;
constexpr int USER_KEY_2 = 13;
constexpr uint32_t KEY_DEBOUNCE_MS = 35;
// Key1: hold once for 3 seconds to open a 2-minute discovery window.
constexpr uint32_t PAIRING_HOLD_MS = 3000;
constexpr uint32_t PAIRING_WINDOW_MS = 120000;
}

namespace AudioConfig {
// 1=逐点输出，不降采样、不经过降采样FIR；2=保留原两倍降采样路径。
constexpr size_t DECIMATION_FACTOR = 1;
static_assert(DECIMATION_FACTOR == 1 || DECIMATION_FACTOR == 2,
              "Audio DSP supports decimation factors 1 and 2 only");
constexpr uint32_t SAMPLE_RATE =
    I2SConfig::CAPTURE_SAMPLE_RATE / DECIMATION_FACTOR;
constexpr uint8_t CHANNELS = 1;
constexpr uint8_t BITS_PER_SAMPLE = 24;
constexpr uint8_t BYTES_PER_SAMPLE = 3;
constexpr int RAW_SHIFT = 8;
constexpr int DC_BLOCK_SHIFT = 8;
// 腔体录音补偿：70 Hz 二阶 + 50 Hz 四阶高通，两级高频高架及可选 PEQ。
// 此开关只控制原腔体 EQ；新增因果均衡和瞬态处理各有独立开关。
// 预衰减 -12 dB，为最高 +9 dB 的高频提升预留余量。
constexpr bool ENABLE_CAVITY_EQ = true;
constexpr float CAVITY_EQ_PRE_GAIN = 0.2511886432f;
// PEQ 接在高架之后；当前中心 500 Hz、带宽 300 Hz、削减 -10 dB。
// 带宽为半增益（当前 -5 dB）两频点间距，不是矩形截止范围。
// ENABLE_CAVITY_PEQ=false 仅旁路 PEQ；总开关关闭时也会旁路 PEQ。
constexpr bool ENABLE_CAVITY_PEQ = true;
constexpr float CAVITY_PEQ_CENTER_HZ = 500.0f;
constexpr float CAVITY_PEQ_BANDWIDTH_HZ = 300.0f;
constexpr float CAVITY_PEQ_GAIN_DB = -10.0f;
static_assert(CAVITY_PEQ_CENTER_HZ > 0.0f &&
                  CAVITY_PEQ_CENTER_HZ < I2SConfig::CAPTURE_SAMPLE_RATE / 2.0f,
              "PEQ center must be between zero and capture Nyquist");
static_assert(CAVITY_PEQ_BANDWIDTH_HZ > 0.0f &&
                  CAVITY_PEQ_BANDWIDTH_HZ < I2SConfig::CAPTURE_SAMPLE_RATE / 2.0f,
              "PEQ bandwidth must be between zero and capture Nyquist");
static_assert(CAVITY_PEQ_GAIN_DB >= -24.0f && CAVITY_PEQ_GAIN_DB <= 0.0f,
              "Cavity PEQ supports cuts between -24 and 0 dB");
static_assert(!ENABLE_CAVITY_EQ ||
                  (I2SConfig::CAPTURE_SAMPLE_RATE == 16000 && RAW_SHIFT == 8),
              "Cavity EQ coefficients require 16 kHz capture and PCM24 input");
static_assert(CAVITY_EQ_PRE_GAIN > 0.0f && CAVITY_EQ_PRE_GAIN <= 1.0f,
              "Cavity EQ pre-gain must be in (0, 1]");

// ==================== 滑动窗口平均滤波（修改后重新编译） ====================
// 位置：去直流、腔体 EQ/PEQ 之后，可选降采样 FIR 之前。
// 算法：当前点与前 N-1 点等权平均，逐点输出，不改变采样率或数据包长度。
// 开关：true=启用；false=完全旁路，保持加入本滤波器之前的输出。
// 与 ENABLE_CAVITY_EQ 相互独立，关闭腔体 EQ 后仍可单独使用滑动平均。
// 新方案默认关闭滑均，避免在语音高频内引入梳状零点。
// 如需恢复旧滑均，须先将 SINGLEMIC_CAUSAL_EQ_MODE 设为 0。
constexpr bool ENABLE_MOVING_AVERAGE = false;
// 窗口长度 N，单位为采集采样点（不是毫秒或数据包），允许 1~64，建议先比较 4/5。
// N=1 等同旁路；兼容窗口为 N=3，默认旁路。N=4/5 的群延迟约为 0.094/0.125 ms。
// 窗口越长通常平滑越强，也越容易削弱辅音和高频细节；它不能只针对爆点。
// 等权平均具有频谱零点：16 kHz 下 N=4 首个零点为 4 kHz，N=5 为 3.2 kHz。
// 历史跨数据包保留；新录音时清零补齐历史，开头 N-1 点按完整窗口平均。
constexpr size_t MOVING_AVERAGE_WINDOW_SAMPLES = 3;
static_assert(MOVING_AVERAGE_WINDOW_SAMPLES >= 1 &&
                  MOVING_AVERAGE_WINDOW_SAMPLES <= 64,
              "Moving average window must contain 1 to 64 capture samples");

// ==================== 采集后、发送前的因果补偿 ====================
// 实际顺序：去直流 -> 可选瞬态抑制 -> 固定预衰减 -> 原腔体 EQ/500 Hz PEQ
// -> 原因果 IIR/FIR -> tonal_v4（-4 dB 余量 + 6 节 IIR）
// -> PCM24 限幅 -> 可选降采样 -> 打包发送。
// 所有状态跨包保留，仅新录音时重置；无需完整录音或未来数据。
constexpr int CAUSAL_EQ_MODE = SINGLEMIC_CAUSAL_EQ_MODE;
// 额外预衰减 -9 dB，与原腔体 EQ 的 -12 dB 合计 -21 dB，给新增增强留余量。
// 此增益在滤波之前施加；MODE=0 时不施加。增大可提高音量，也增加削波风险。
constexpr float CAUSAL_EQ_PRE_GAIN = 0.3548133892f;
// 以下参数针对 16 kHz 采集率，均追加在原腔体 EQ 之后。
// 高通/低通均为二阶 Butterworth；单位 Hz。
constexpr float CAUSAL_HIGHPASS_HZ = 100.0f;
constexpr float CAUSAL_LOWPASS_HZ = 6000.0f;
// 低频隆起削减：中心频率 Hz、Q（越大覆盖越窄）、中心增益 dB。
constexpr float CAUSAL_PEQ_CENTER_HZ = 180.0f;
constexpr float CAUSAL_PEQ_Q = 2.0f;
constexpr float CAUSAL_PEQ_GAIN_DB = -6.0f;
// 清晰度频段峰值增强：中心频率 Hz、Q、中心增益 dB；适度提升以减轻高频瞬态突出。
constexpr float CAUSAL_PRESENCE_HZ = 2000.0f;
constexpr float CAUSAL_PRESENCE_Q = 1.0f;
constexpr float CAUSAL_PRESENCE_GAIN_DB = 3.0f;
// 高频搁架：转折频率 Hz、最终高频增益 dB；搁架斜率固定 S=1。
constexpr float CAUSAL_SHELF_HZ = 4500.0f;
constexpr float CAUSAL_SHELF_GAIN_DB = 6.0f;
// 已关闭滑均，因此本链不再加入 MA3 逆补偿。直接采集输入不需要补偿不存在的滑均。
// IIR 参数仅在启动时换算系数；采样循环不计算 sin/cos/pow，也不动态分配内存。
// FIR 使用预生成系数：修改上面频点/Q/增益后，须运行 tools/generate_causal_fir.py。
static_assert(CAUSAL_EQ_MODE == 0 || !ENABLE_MOVING_AVERAGE ||
                  MOVING_AVERAGE_WINDOW_SAMPLES == 1,
              "Causal EQ targets no moving average: disable it or select MODE=0");
static_assert(CAUSAL_EQ_PRE_GAIN > 0.0f && CAUSAL_EQ_PRE_GAIN <= 1.0f,
              "Causal EQ pre-gain must be in (0, 1]");
static_assert(CAUSAL_PEQ_GAIN_DB >= -24 && CAUSAL_PEQ_GAIN_DB <= 24 &&
                  CAUSAL_PRESENCE_GAIN_DB >= -24 && CAUSAL_PRESENCE_GAIN_DB <= 24 &&
                  CAUSAL_SHELF_GAIN_DB >= -24 && CAUSAL_SHELF_GAIN_DB <= 24,
              "Causal EQ gains must be within -24..24 dB");
static_assert(CAUSAL_HIGHPASS_HZ > 0 && CAUSAL_HIGHPASS_HZ < CAUSAL_LOWPASS_HZ &&
                  CAUSAL_LOWPASS_HZ < 8000 && CAUSAL_PEQ_CENTER_HZ > 0 &&
                  CAUSAL_PEQ_CENTER_HZ < 8000 && CAUSAL_PRESENCE_HZ > 0 &&
                  CAUSAL_PRESENCE_HZ < 8000 && CAUSAL_SHELF_HZ > 0 &&
                  CAUSAL_SHELF_HZ < 8000 && CAUSAL_PEQ_Q > 0 && CAUSAL_PRESENCE_Q > 0,
              "Causal EQ frequencies/Q outside the 16 kHz design range");
static_assert((CAUSAL_EQ_MODE == 0 && !ENABLE_CAVITY_EQ) ||
                  I2SConfig::CAPTURE_SAMPLE_RATE == 16000,
              "Causal/cavity EQ requires 16 kHz capture");

// ==================== 最新 tonal_v4 追加补偿 ====================
// 与 processed_tonal_v4_20261208 上位机模拟保持相同顺序、系数及固定余量：
// -4 dB -> 50 Hz/-4 dB 低架 -> 50–100 Hz/-12 dB PEQ
// -> -18 dB 低频补偿（两节）-> 875.3996 Hz/Q1.904755/+18 dB PEQ
// -> 4 kHz/-6 dB 高频高架。合计六节；不新增 HP100 或 LP6000。
// 这是对现有固件 EQ 的追加，原 EQ 中的 HP100/LP6000 仍保留，
// 因为上位机试听的 raw 本身已含原固件响应。
// 精确参数/系数位于 tonal_v4_coefficients.h；生成源为 tools/tonal_v4_reference.json。
constexpr bool ENABLE_TONAL_V4 = SINGLEMIC_ENABLE_TONAL_V4 != 0;
static_assert(!ENABLE_TONAL_V4 || I2SConfig::CAPTURE_SAMPLE_RATE == 16000,
              "Tonal v4 coefficients require 16 kHz capture");

// ==================== 选择性高频瞬态抑制（独立于 IIR/FIR） ====================
// 仅异常触发时暂时削减高频残差；未触发时原样通过，不连续平均整段波形。
// 默认关闭：现有样本未证明它稳定提高识别率；如爆点明显可开启后比较新录音。
// 检测器位于去直流之后、所有 EQ/预衰减之前，阈值对应归一化满幅 PCM。
constexpr bool ENABLE_TRANSIENT_SUPPRESSION = false;
constexpr float TRANSIENT_SPLIT_HZ = 2200.0f;      // 高频检测/处理分支起始频率 Hz。
constexpr float TRANSIENT_THRESHOLD_DB = 15.0f;    // 高频幅度超过历史背景多少 dB 才触发。
constexpr float TRANSIENT_FLOOR_DBFS = -30.0f;     // 绝对触发下限 dBFS，越低越敏感。
constexpr float TRANSIENT_BACKGROUND_MS = 30.0f;  // 历史高频背景跟踪时常 ms。
constexpr float TRANSIENT_ATTACK_MS = 0.08f;      // 触发后增益下降建立时间 ms。
constexpr float TRANSIENT_RELEASE_MS = 4.0f;      // 增益恢复时间 ms，过长会压低辅音。
constexpr float TRANSIENT_MAX_EVENT_MS = 3.0f;    // 一次连续超阈值最多处理时长 ms。
constexpr float TRANSIENT_MAX_CUT_DB = 9.0f;      // 高频残差最大削减 dB，0=不削减。
static_assert(TRANSIENT_SPLIT_HZ > 0 && TRANSIENT_SPLIT_HZ < 8000 &&
                  TRANSIENT_THRESHOLD_DB > 0 && TRANSIENT_FLOOR_DBFS < 0 &&
                  TRANSIENT_BACKGROUND_MS > 0 && TRANSIENT_ATTACK_MS > 0 &&
                  TRANSIENT_RELEASE_MS > 0 && TRANSIENT_MAX_EVENT_MS > 0 &&
                  TRANSIENT_MAX_EVENT_MS <= 100 && TRANSIENT_MAX_CUT_DB >= 0 &&
                  TRANSIENT_MAX_CUT_DB <= 24,
              "Invalid transient suppression parameters");

constexpr size_t ANTI_ALIAS_TAPS = 5;
static_assert(ANTI_ALIAS_TAPS == 5,
              "Decimation FIR requires exactly five taps");
}

#define SINGLEMIC_TRANSPORT_BLE_NOTIFY 1
#define SINGLEMIC_TRANSPORT_CLASSIC_SPP 2

/* ==================== 蓝牙传输模式选择 ====================
下面两行只能启用一行：

1. 经典蓝牙 SPP：
   保留 CLASSIC_SPP 这行，注释 BLE_NOTIFY 那行。

2. BLE Notify：
   注释 CLASSIC_SPP 这行，取消 BLE_NOTIFY 那行的注释。

当前默认：经典蓝牙 SPP。*/

#ifndef SINGLEMIC_TRANSPORT_MODE
#define SINGLEMIC_TRANSPORT_MODE SINGLEMIC_TRANSPORT_CLASSIC_SPP
// #define SINGLEMIC_TRANSPORT_MODE SINGLEMIC_TRANSPORT_BLE_NOTIFY
#endif

#if SINGLEMIC_TRANSPORT_MODE != SINGLEMIC_TRANSPORT_BLE_NOTIFY && \
    SINGLEMIC_TRANSPORT_MODE != SINGLEMIC_TRANSPORT_CLASSIC_SPP
#error "Unsupported SINGLEMIC_TRANSPORT_MODE"
#endif

namespace TransportConfig {
enum class Mode : uint8_t {
  BLE_NOTIFY = SINGLEMIC_TRANSPORT_BLE_NOTIFY,
  CLASSIC_SPP = SINGLEMIC_TRANSPORT_CLASSIC_SPP,
};

constexpr Mode MODE = static_cast<Mode>(SINGLEMIC_TRANSPORT_MODE);
constexpr char DEVICE_NAME[] = "ESP32HHHH";
}

// Shared wire format. Keep this BLE-MTU-sized so both transports emit the
// same packets and the receiver can use one decoder.
namespace PacketConfig {
constexpr size_t MAX_PACKET_FRAMES = 76;
constexpr size_t HEADER_BYTES = 14;
constexpr size_t CRC_BYTES = 2;
constexpr size_t MAX_PAYLOAD_BYTES =
    MAX_PACKET_FRAMES * AudioConfig::CHANNELS *
    AudioConfig::BYTES_PER_SAMPLE;
constexpr size_t MAX_PACKET_BYTES =
    HEADER_BYTES + MAX_PAYLOAD_BYTES + CRC_BYTES;
}

namespace BLEConfig {
constexpr char SERVICE_UUID[] =
    "6e400001-b5a3-f393-e0a9-e50e24dcca9e";
constexpr char AUDIO_UUID[] =
    "6e400003-b5a3-f393-e0a9-e50e24dcca9e";
constexpr uint16_t REQUESTED_MTU = 247;
constexpr uint16_t CONNECTION_INTERVAL_MIN = 12;
constexpr uint16_t CONNECTION_INTERVAL_MAX = 18;
constexpr uint16_t CONNECTION_LATENCY = 0;
constexpr uint16_t CONNECTION_TIMEOUT = 400;
constexpr size_t PACKET_QUEUE_DEPTH = 96;
constexpr uint32_t NOTIFY_TIMEOUT_MS = 100;
constexpr uint32_t NOTIFY_RETRY_DELAY_MS = 10;
constexpr uint8_t NOTIFY_MAX_ATTEMPTS = 3;
}

namespace SPPConfig {
constexpr size_t PACKET_QUEUE_DEPTH = 64;
constexpr uint32_t CONTROL_QUEUE_TIMEOUT_MS = 100;
constexpr uint32_t WRITE_TIMEOUT_MS = 2000;
// Coalesce queued DATA packets without changing the shared wire protocol.
// Four full packets occupy 976 bytes, below ESP_SPP_MAX_MTU (990 bytes).
constexpr size_t WRITE_BATCH_PACKETS = 4;
constexpr size_t WRITE_BATCH_BYTES =
    WRITE_BATCH_PACKETS * PacketConfig::MAX_PACKET_BYTES;
constexpr uint32_t WRITE_RETRY_DELAY_MS = 5;
constexpr uint32_t SENDER_TASK_STACK = 4096;  // Bytes, not StackType_t words.
constexpr UBaseType_t SENDER_TASK_PRIORITY = 2;
constexpr BaseType_t SENDER_TASK_CORE = 0;
}

static_assert(PacketConfig::MAX_PACKET_BYTES <= 244,
              "Shared audio packet must remain BLE MTU 247 compatible");

#endif
