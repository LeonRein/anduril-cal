"""Analysis of anduril-cal camera recordings.

Modules:
  io        load and check sequence timelines and recordings
  timing    find the sequence in a recording (sync patterns, tick rate, drift)
  segment   per-step robust means, dark level
  response  camera response from the ruler steps (camera value -> linear light)
  measure   results of one recording (exp curve, range ratios, path ratios, ramp)
  merge     combine several recordings (short and long exposure) of one sequence
  report    JSON, Markdown and PNG output
"""
