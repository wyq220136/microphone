// Offline candidate only; not installed in firmware.
// Order per row: b0, b1, b2, a1, a2; a0=1.
static constexpr float kLowShelfIIR4[2][5] = {
  {1.0618294477e+00f, -1.7151119709e+00f, 6.7725545168e-01f, -1.6933159828e+00f, 7.6088082790e-01f},
  {8.2763063908e-01f, -1.5481121540e+00f, 7.3203140497e-01f, -1.5376112461e+00f, 5.7016301155e-01f},
};
