#include "causal_audio_filter.h"

#include <math.h>

#if SINGLEMIC_CAUSAL_EQ_MODE >= 2
#include "causal_fir_coefficients.h"
#endif

namespace {
constexpr double kPi = 3.14159265358979323846;
struct Sos { float b0, b1, b2, a1, a2; };

Sos normalize(double b0, double b1, double b2,
              double a0, double a1, double a2) {
  return Sos{static_cast<float>(b0/a0), static_cast<float>(b1/a0),
             static_cast<float>(b2/a0), static_cast<float>(a1/a0),
             static_cast<float>(a2/a0)};
}

Sos butterworth(float hz, bool highpass) {
  const double w = 2.0*kPi*hz/I2SConfig::CAPTURE_SAMPLE_RATE;
  const double c = cos(w), a = sin(w)/sqrt(2.0);
  const double b0 = highpass ? (1.0+c)/2.0 : (1.0-c)/2.0;
  const double b1 = highpass ? -(1.0+c) : 1.0-c;
  return normalize(b0,b1,b0,1.0+a,-2.0*c,1.0-a);
}

Sos peak(float hz, float q, float db) {
  const double w = 2.0*kPi*hz/I2SConfig::CAPTURE_SAMPLE_RATE;
  const double c = cos(w), alpha = sin(w)/(2.0*q), a = pow(10.0,db/40.0);
  return normalize(1.0+alpha*a,-2.0*c,1.0-alpha*a,
                   1.0+alpha/a,-2.0*c,1.0-alpha/a);
}

Sos highShelf(float hz, float db) {
  const double w = 2.0*kPi*hz/I2SConfig::CAPTURE_SAMPLE_RATE;
  const double a = pow(10.0,db/40.0), c = cos(w);
  const double beta = 2.0*sqrt(a)*sin(w)/sqrt(2.0);
  return normalize(a*((a+1)+(a-1)*c+beta),-2*a*((a-1)+(a+1)*c),
                   a*((a+1)+(a-1)*c-beta),
                   (a+1)-(a-1)*c+beta,2*((a-1)-(a+1)*c),
                   (a+1)-(a-1)*c-beta);
}

// 启动时计算一次；采样循环只有浮点乘加，没有三角函数/幂函数。
const Sos kEqualizer[] = {
    butterworth(AudioConfig::CAUSAL_HIGHPASS_HZ,true),
    peak(AudioConfig::CAUSAL_PEQ_CENTER_HZ,AudioConfig::CAUSAL_PEQ_Q,
         AudioConfig::CAUSAL_PEQ_GAIN_DB),
    peak(AudioConfig::CAUSAL_PRESENCE_HZ,AudioConfig::CAUSAL_PRESENCE_Q,
         AudioConfig::CAUSAL_PRESENCE_GAIN_DB),
    highShelf(AudioConfig::CAUSAL_SHELF_HZ,AudioConfig::CAUSAL_SHELF_GAIN_DB),
    butterworth(AudioConfig::CAUSAL_LOWPASS_HZ,false)};
const Sos kTransientLowpass = butterworth(AudioConfig::TRANSIENT_SPLIT_HZ,false);
const float kTransientFloor = pow(10.0,AudioConfig::TRANSIENT_FLOOR_DBFS/20.0);
const float kTransientRatio = pow(10.0,AudioConfig::TRANSIENT_THRESHOLD_DB/20.0);
const float kTransientMinimumGain = pow(10.0,-AudioConfig::TRANSIENT_MAX_CUT_DB/20.0);
const float kBackground = exp(-1000.0/(I2SConfig::CAPTURE_SAMPLE_RATE*AudioConfig::TRANSIENT_BACKGROUND_MS));
const float kAttack = exp(-1000.0/(I2SConfig::CAPTURE_SAMPLE_RATE*AudioConfig::TRANSIENT_ATTACK_MS));
const float kRelease = exp(-1000.0/(I2SConfig::CAPTURE_SAMPLE_RATE*AudioConfig::TRANSIENT_RELEASE_MS));
const uint32_t kMaxRun = static_cast<uint32_t>(
    I2SConfig::CAPTURE_SAMPLE_RATE*AudioConfig::TRANSIENT_MAX_EVENT_MS/1000.0f+0.5f);

inline float biquad(float input, const Sos &c, float *state) {
  const float output = c.b0*input+state[0];
  state[0] = c.b1*input-c.a1*output+state[1];
  state[1] = c.b2*input-c.a2*output;
  return output;
}
}  // namespace

void CausalAudioFilter::reset() {
  for (auto &s : eqState_) { s[0]=0; s[1]=0; }
  for (auto &s : firHistory_) s=0;
  firPosition_=0;
  transientLowpassState_[0]=transientLowpassState_[1]=0;
  transientBackground_=kTransientFloor/kTransientRatio;
  transientGain_=1;
  transientRun_=0;
}

float CausalAudioFilter::suppressTransient(float input) {
  if (!AudioConfig::ENABLE_TRANSIENT_SUPPRESSION) return input;
  const float low=biquad(input,kTransientLowpass,transientLowpassState_);
  const float high=input-low, magnitude=fabsf(high);
  const float threshold=fmaxf(kTransientFloor,transientBackground_*kTransientRatio);
  if (magnitude>threshold) {
    if (transientRun_<=kMaxRun) ++transientRun_;
  } else {
    transientRun_=0;
  }
  float desired=1.0f;
  if (magnitude>threshold && transientRun_<=kMaxRun) {
    desired=fmaxf(kTransientMinimumGain,threshold/magnitude);
  }
  const float smoothing=desired<transientGain_ ? kAttack : kRelease;
  transientGain_=smoothing*transientGain_+(1.0f-smoothing)*desired;
  transientBackground_=kBackground*transientBackground_+
      (1.0f-kBackground)*fminf(magnitude,threshold);
  // 不触发时恢复为原输入，正常音频没有固定的低通或梳状陷波。
  return input+(transientGain_-1.0f)*high;
}

float CausalAudioFilter::equalize(float input) {
#if SINGLEMIC_CAUSAL_EQ_MODE == 0
  return input;
#elif SINGLEMIC_CAUSAL_EQ_MODE == 1
  for (size_t i=0; i<kSections; ++i) input=biquad(input,kEqualizer[i],eqState_[i]);
  return input;
#else
#if SINGLEMIC_CAUSAL_EQ_MODE == 2
  const float *taps=CausalFir::kMinimum257;
#elif SINGLEMIC_CAUSAL_EQ_MODE == 3
  const float *taps=CausalFir::kMinimum513;
#else
  const float *taps=CausalFir::kLinear513;
#endif
  firHistory_[firPosition_]=input;
  float output=0;
  // 两段连续反向遍历，避免每个抽头都做取模运算。
  size_t k=0, position=firPosition_+1;
  while (position>0) output+=taps[k++]*firHistory_[--position];
  position=kFirTaps;
  while (k<kFirTaps) output+=taps[k++]*firHistory_[--position];
  if (++firPosition_==kFirTaps) firPosition_=0;
  return output;
#endif
}
