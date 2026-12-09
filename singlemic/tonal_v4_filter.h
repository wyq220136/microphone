#ifndef SINGLEMIC_TONAL_V4_FILTER_H_
#define SINGLEMIC_TONAL_V4_FILTER_H_

#include "cfg.h"
#include "tonal_v4_coefficients.h"

// v4 上位机试听链的逐点因果实现；无前视、无动态分配、无中间级限幅。
class TonalV4Filter {
 public:
  void reset() {
    for (auto &state : state_) state[0] = state[1] = 0.0f;
  }

  // 输入/输出可为归一化 PCM 或 PCM24 浮点单位，使用同一幅度单位。
  float process(float input) {
    if (!AudioConfig::ENABLE_TONAL_V4) return input;
    input *= TonalV4::kPreGain;
    for (size_t i = 0; i < TonalV4::kSections; ++i) {
      const float *c = TonalV4::kSos[i];
      float *state = state_[i];
      const float output = c[0] * input + state[0];
      state[0] = c[1] * input - c[3] * output + state[1];
      state[1] = c[2] * input - c[4] * output;
      input = output;
    }
    return input;
  }

 private:
  float state_[TonalV4::kSections][2] = {};
};

#endif
