# Scenario display labels shared by annual_graphs.R and "county and hourly graphs.R".
# Edit labels here only. Every value of "turnover" should have an entry; the order
# here is not used for plotting (each script sets its own scenario order).

to <- c(
  baseline        = "Baseline",
  # v2 (Scout batch/bss-v2, run 2026-11-16)
  aeo             = "AEO 2026 Baseline",
  ref             = "Reference Case",
  fossil          = "High Oil and Gas Supply",
  first_cost      = "Lowest First Cost",
  agg             = "High-Efficiency Load Growth",
  agg_elec        = "High Load Growth",
  agg_elec_dual   = "Dual-Fuel Load Growth",
  agg_elec_hdc    = "Data Center Load Growth",
  agg_neutral     = "High Efficiency Innovation",
  # v1 and older scenarios
  stated_policies = "Stated Policies",
  mid             = "Mid",
  high            = "High",
  state           = "State and Local Action",
  accel           = "Accelerated Innovation",
  breakthrough    = "Breakthrough",
  brk             = "Breakthrough",
  ineff           = "Inefficient",
  dual_switch     = "Dual Switch",
  high_switch     = "High Switch",
  min_switch      = "Min Switch"
)

# same labels wrapped onto multiple lines, for narrow facet strips
to_wrap <- setNames(stringr::str_wrap(to, width = 20), names(to))
