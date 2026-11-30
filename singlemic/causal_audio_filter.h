#ifndef SINGLEMIC_CAUSAL_AUDIO_FILTER_H_
#define SINGLEMIC_CAUSAL_AUDIO_FILTER_H_

#include "cfg.h"

// 采集率下的逐点因果处理；固定内存，状态跨数据包保存。
class CausalAudioFilter {
 public:
  void reset();
  // 输入/输出为归一化 PCM；该步骤位于 EQ/预衰减之前。
  float suppressTransient(float input);
  // 输入/输出保持相同幅度单位；不在这里限幅、归一化或调整采样点数。
  float equalize(float input);

 private:
  static constexpr size_t kSections = 5;
  static constexpr size_t kFirTaps =
      AudioConfig::CAUSAL_EQ_MODE == 2 ? 257 :
      (AudioConfig::CAUSAL_EQ_MODE == 3 || AudioConfig::CAUSAL_EQ_MODE == 4 ? 513 : 1);
  float eqState_[kSections][2] = {};
  float firHistory_[kFirTaps] = {};
  size_t firPosition_ = 0;
  float transientLowpassState_[2] = {};
  float transientBackground_ = 0.0f;
  float transientGain_ = 1.0f;
  uint32_t transientRun_ = 0;
};

#endif
