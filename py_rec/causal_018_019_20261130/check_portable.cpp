// 主机数值对照程序；不初始化设备、不发送数据、不修改固件。
#include "streaming_filters.h"
#include "coefficients/causal_coefficients.h"
#include <fstream>
#include <string>
#include <cmath>
int main(int argc,char **argv) {
  if(argc!=4) return 1;
  std::ifstream in(argv[2],std::ios::binary);
  std::ofstream out(argv[3],std::ios::binary);
  if(!in || !out) return 2;
  float g=std::pow(10.f,-21.f/20.f),x,y;
  StreamingSOS<8> iir(iir_sos,g);
  StreamingFIR<257> f257(fir_min257_taps,g);
  StreamingFIR<513> f513(fir_min513_taps,g),linear(fir_linear513_taps,g);
  std::string mode(argv[1]);
  while(in.read(reinterpret_cast<char*>(&x),sizeof(x))) {
    if(mode=="iir") y=iir.process(x);
    else if(mode=="fir_min257") y=f257.process(x);
    else if(mode=="fir_min513") y=f513.process(x);
    else if(mode=="fir_linear513") y=linear.process(x);
    else return 3;
    out.write(reinterpret_cast<char*>(&y),sizeof(y));
  }
  return 0;
}
