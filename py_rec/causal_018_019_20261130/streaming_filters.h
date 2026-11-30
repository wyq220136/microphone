// 可移植的逐点因果 EQ 示例。本文件未接入 singlemic，也不包含神经网络。
// 系数由 coefficients/causal_coefficients.h 提供；状态必须跨音频包保留。
#pragma once
#include <cstddef>

template <std::size_t Sections> class StreamingSOS {
 public:
  // gain 是固定输入增益；不是依赖未来的整段响度归一化。
  StreamingSOS(const float (&coeff)[Sections][6], float gain)
      : coeff_(coeff), gain_(gain) { reset(); }
  void reset() { for (auto &s : state_) { s[0]=0; s[1]=0; } }
  float process(float input) {
    float x=input*gain_;
    for (std::size_t i=0; i<Sections; ++i) {
      const float *c=coeff_[i];  // a0 必须为 1。
      float y=c[0]*x+state_[i][0];
      state_[i][0]=c[1]*x-c[4]*y+state_[i][1];
      state_[i][1]=c[2]*x-c[5]*y;
      x=y;
    }
    return x;
  }
 private:
  const float (&coeff_)[Sections][6];
  float gain_,state_[Sections][2];
};

template <std::size_t Taps> class StreamingFIR {
 public:
  StreamingFIR(const float (&coeff)[Taps], float gain)
      : coeff_(coeff), gain_(gain) { reset(); }
  void reset() { for (auto &s : history_) s=0; write_=0; }
  float process(float input) {
    history_[write_]=input*gain_;
    float output=0; std::size_t pos=write_;
    for (std::size_t k=0; k<Taps; ++k) {
      output+=coeff_[k]*history_[pos];
      pos=(pos==0) ? Taps-1 : pos-1;
    }
    write_=(write_+1)%Taps;
    return output;
  }
 private:
  const float (&coeff_)[Taps];
  float gain_,history_[Taps];
  std::size_t write_;
};
