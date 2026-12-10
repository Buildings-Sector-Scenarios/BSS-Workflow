# ---- working dir & packages ---------------------------------------------------
setwd("R")

# install the packages if not already installed
packages <- c("tidyverse", "scales")
install.packages(setdiff(packages, rownames(installed.packages())))

# load required packages
library(tidyverse)
library(scales)
theme_set(theme_bw())

# ---- scenarios & IO -----------------------------------------------------------
# All scenarios available in your TSVs (unchanged)
# v1: c("brk", "fossil", "accel", "aeo", "ref", "state", "dual_switch", "high_switch", "min_switch")
scenarios <- c("aeo", "ref", "fossil", "first_cost", "agg", "agg_elec",
               "agg_elec_dual", "agg_elec_hdc", "agg_neutral")

# scenario used to keep the baseline rows (unchanged)
scenario_for_baseline <- "aeo"

# I/O locations (unchanged names)
input_dir   <- "../scout/scout_tsv"   # where TSVs live
filename_prefix <- ""
graph_dir   <- "graphs/annual_results"        # where graphs are written

# ---- read data ----------------------------------------------------------------
wide <- data.frame()
# Scout results - output of calc_annual (unchanged logic)
for (scen in scenarios){
  if (scen == scenario_for_baseline){
    wide <- bind_rows(
      wide,
      read_tsv(paste0(input_dir, "/scout_annual_state_", scen, ".tsv"))
    )
  } else{
    wide <- bind_rows(
      wide,
      read_tsv(paste0(input_dir, "/scout_annual_state_", scen, ".tsv")) %>%
        filter(turnover != "baseline")
    )
  }
}

# nice names for the Scout measures (unchanged)
mm <- read_tsv("../map_meas/measure_map.tsv")
mm_long <- pivot_longer(
  mm %>% select(-c(original_ann:measure_ts)) %>%
    rename(measure_ann = measure_desc_simple,
           original_ann = original_desc_simple),
  names_to = "tech_stage",
  values_to = "description",
  original_ann:measure_ann
)

# ---- labellers & colors (unchanged) -------------------------------------------
# labels for turnover (scenario) facets
# Scout scenarios -- every value of "turnover" should be here
# this is the order they'll be shown in facet plots, etc
# scenario labels (to, to_wrap) are shared with "county and hourly graphs.R"
source("scenario_labels.R")

# sector labels
sec <- c(com = "Commercial", res = "Residential", all = "All Buildings")

# end-use labels
eu <- c(
  `Computers and Electronics` = "Computers and Electronics",
  Cooking = "Cooking",
  `Cooling (Equip.)` = "Cooling",
  `Heating (Equip.)` = "Heating",
  Lighting = "Lighting",
  Other = "Other",
  Refrigeration = "Refrigeration",
  Ventilation = "Ventilation",
  `Water Heating` = "Water Heating"
)

# fill colors (unchanged palette)
colors <- c(
  "#1e4c71", "#377eb8", "#b3cde3",
  "#8d0c0d", "#e41a1c", "#fbb4ae",
  "#be9829", "#ffce3b", "#fef488",
  "#5c2d63", "#984ea3", "#decbe4",
  "#be5d00", "#ff7f00", "#fed9a6",
  "#2c6b2a", "#4daf4a", "#ccebc5",
  "#653215", "#a65628", "#cc997f",
  "#5d5d5d", "#999999", "gray80"
)

# ---- fixed color maps ----------------------------------------------------------
# scale_fill_manual(values = <unnamed vector>) hands out colors in the order of the
# categories present in each plot, so the same technology changed color between
# plots and runs. These named maps pin each end use / fuel / technology to a color.
extra_colors <- c(
  "#0b2b45", "#6baed6", "#deebf7", "#54060a", "#fb6a4a", "#fee0d2",
  "#7a5f12", "#d9a400", "#fffbd5", "#3a1a40", "#c39bd3", "#f3e8f6",
  "#7a3b00", "#fdae6b", "#fff1e0", "#1a4419", "#a1d99b", "#edf8e9",
  "#3d1e0c", "#d08c60", "#eedccf", "#333333", "#cccccc", "gray95"
)
all_colors <- c(colors, extra_colors)

# end uses: same colors as before when all 9 are present
eu_colors <- setNames(colors[seq_along(eu)], sort(names(eu)))

fuel_colors <- c(
  Biomass = "#1e4c71", `Distillate/Other` = "#377eb8", `Natural Gas` = "#b3cde3",
  Propane = "#8d0c0d", `Other fossil` = "#5d5d5d", Electric = "#ffce3b"
)

# main heating / water heating technologies: pinned to the colors used in v1.1 plots
# (ASHP and commercial HP share colors; they never appear in the same plot)
tech_fixed <- c(
  `ASHP, best` = "#1e4c71", `ASHP, best with fossil backup` = "#377eb8",
  `ASHP, breakthrough` = "#b3cde3", `ASHP, breakthrough with fossil backup` = "#2c6b2a",
  `ASHP, ESTAR` = "#8d0c0d", `ASHP, ESTAR with fossil backup` = "#e41a1c",
  `ASHP, minimum efficiency` = "#fbb4ae", `ASHP, reference` = "#be9829",
  `HP, best` = "#1e4c71", `HP, best with fossil backup` = "#377eb8",
  `HP, breakthrough` = "#b3cde3", `HP, breakthrough with fossil backup` = "#2c6b2a",
  `HP, ESTAR` = "#8d0c0d", `HP, ESTAR with fossil backup` = "#e41a1c",
  `HP, minimum efficiency` = "#fbb4ae", `HP, reference` = "#be9829",
  `Boiler, best HP` = "#be5d00", `Boiler, best HP with fossil backup` = "#ff7f00",
  `Boiler, breakthrough HP with fossil backup` = "#fed9a6",
  `HP boiler, best` = "#be5d00", `HP boiler, best with fossil backup` = "#ff7f00",
  `Boiler, electric` = "#ffce3b", ER = "#fef488",
  GSHP = "#5c2d63", `GSHP, ESTAR` = "#984ea3", NGHP = "#4daf4a",
  `Heating, codes and BPS` = "#decbe4",
  `Water heater, HP, best` = "#1e4c71", `Water heater, HP, breakthrough` = "#b3cde3",
  `Water heater, HP, ESTAR` = "#8d0c0d", `Water heater, HP, minimum efficiency` = "#fbb4ae",
  `Water heater` = "#be9829", `Water heater, resistance` = "#fef488",
  `Water heater, codes and BPS` = "#decbe4", `Water heater, fossil` = "#5d5d5d",
  `Water heater, gap` = "gray80"
)
# every other technology in measure_map.tsv gets a spare color, in alphabetical order
all_desc <- sort(unique(na.omit(c(mm$original_desc_simple, mm$measure_desc_simple))))
other_desc <- setdiff(all_desc, names(tech_fixed))
spare_colors <- setdiff(all_colors, tech_fixed)
tech_colors <- c(tech_fixed, setNames(rep_len(spare_colors, length(other_desc)), other_desc))

# technology x fuel combinations used in the fossil technology plots
fossil_fuels <- c("Biomass", "Distillate/Other", "Natural Gas", "Other fossil", "Propane")
tech_fuel_keys <- sort(as.vector(outer(all_desc, fossil_fuels, paste)))
tech_fuel_colors <- setNames(rep_len(all_colors, length(tech_fuel_keys)), tech_fuel_keys)

h_1<-3.4 #height for one row
h_2<-6 #height for two rows
h_3<-8.6 #height for three rows

# ---- states to show (unchanged) -----------------------------------------------
# example states for heating/cooling state panels
states <- c("WA","CA","MA","FL")
state_height<-length(states)*1.8

# ---- scenario-set helper & plotting -------------------------------------------
# Scenario sets (ALWAYS start with "AEO 2026" = turnover "baseline"):
#   S1: core range -- AEO, Reference, High Oil & Gas, First Cost, High Eff. Innovation, High Load, High-Eff. Load
#   S2: High Load Growth sensitivities -- dual fuel backup, high data center load
# v1 sets:
# set1_codes <- c("aeo","ref","fossil","state","accel","brk")
# set2_codes <- c("aeo","min_switch","dual_switch","high_switch")
# setall_codes <- c("aeo","ref","fossil","state","accel","brk","min_switch","dual_switch","high_switch")
# v2 sets: S1 = core range, S2 = agg_elec sensitivities (dual fuel, high data center)
set1_codes <- c("aeo","ref","fossil","first_cost","agg_neutral","agg_elec","agg")
set2_codes <- c("aeo","agg_elec","agg_elec_dual","agg_elec_hdc")
setall_codes <- c("aeo","ref","fossil","first_cost","agg_neutral","agg_elec","agg","agg_elec_dual","agg_elec_hdc")

# factor & filter to a given set while preserving desired order
.make_factor <- function(df, codes) {
  df %>%
    filter(turnover %in% codes) %>%
    mutate(turnover = factor(turnover, levels = codes, ordered = TRUE))
}



# master plotting function for a single set (adds filename suffix)
.make_split_plots_for <- function(df_in, suffix_tag, mm_long_ref, state_vec, to_lab, sec_lab, eu_lab, colors_vec) {

  # dynamic sizes for the set
  scen_levels <- levels(df_in$turnover)
  nscen <- length(scen_levels)
  width_set <- (1 + nscen) * 1.8
  state_height <- length(state_vec) * 1.8

  # ----- 1) national, Electric -------------------------------------------------
  message(paste0("printing national electric ", suffix_tag))
  df_in %>% filter(fuel=="Electric") %>%
    group_by(year, sector, end_use, turnover) %>%
    summarize(kwh = sum(state_ann_kwh)/1e9, .groups="drop") %>%
    ggplot(aes(x=year,y=kwh,fill=end_use)) +
    geom_area() +
    facet_grid(sector ~ turnover,
               labeller = labeller(turnover = to_lab, sector = sec_lab)) +
    scale_y_continuous("TWh", labels = comma_format(),
                       expand = expansion(add=0, mult=c(0,.05))) +
    scale_x_continuous(name = "", expand=c(0,0), breaks = seq(2030,2050,by=10)) +
    scale_fill_manual(name = "", labels = eu_lab, values = eu_colors) +
    theme(strip.background = element_blank(),
          strip.text.y = element_text(angle=-90, size=10),
          strip.text.x = element_text(size=10))
  ggsave(paste0(graph_dir,"/national_annual_sector_eu_scenario_elec", suffix_tag, ".jpeg"),
         device="jpeg", width=width_set, height=h_2, units="in")


  # ----- 1b) national, by fuel -------------------------------------------
  message(paste0("printing national by fuel ", suffix_tag))
  df_in %>%
    group_by(year, sector, fuel, turnover) %>%
    summarize(kwh = sum(state_ann_kwh)/1e9, .groups="drop") %>%
    ggplot(aes(x=year,y=kwh,fill=fuel)) +
    geom_area() +
    facet_grid(sector ~ turnover,
               labeller = labeller(turnover = to_lab, sector = sec_lab)) +
    scale_y_continuous("TWh", labels = comma_format(),
                       expand = expansion(add=0, mult=c(0,.05))) +
    scale_x_continuous(name = "", expand=c(0,0), breaks = seq(2030,2050,by=10)) +
    scale_fill_manual(name = "", labels = eu_lab, values = fuel_colors) +
    theme(strip.background = element_blank(),
          strip.text.y = element_text(angle=-90, size=10),
          strip.text.x = element_text(size=10))
  ggsave(paste0(graph_dir,"/national_annual_sector_scenario_all_fuels", suffix_tag, ".jpeg"),
         device="jpeg", width=width_set, height=h_2, units="in")


  # ----- 3) national by tech type ---------------------------------------------
  with_shapes <- df_in %>%
    filter(fuel=="Electric") %>%
    left_join(mm_long_ref,
              by=c("meas",
                   "end_use" = "Scout_end_use",
                   "tech_stage",
                   "sector"))

  with_shapes_agg <- with_shapes %>%
    group_by(year, end_use, turnover, sector, description) %>%
    summarize(TWh = sum(state_ann_kwh)/1e9, .groups="drop")

  # 3a) HVAC (Cooling/Heating/Ventilation)
  message(paste0("printing hvac ", suffix_tag))
  for (s in c("com","res")) {
    h <- ifelse(s=="res", 5, 5)
    with_shapes_agg %>%
      group_by(description) %>% filter(sum(TWh) > 1) %>% ungroup() %>%
      filter(end_use %in% c("Cooling (Equip.)","Heating (Equip.)","Ventilation"),
             sector == s) %>%
      ggplot(aes(x=year, y=TWh, fill=description)) +
      geom_area() +
      facet_grid(end_use ~ turnover,
                 labeller = labeller(turnover = to_lab, end_use = eu_lab)) +
      scale_y_continuous("TWh",
                         labels = comma_format(),
                         expand = expansion(add=0, mult=c(0,.05))) +
      scale_x_continuous(name="", expand=c(0,0), breaks=seq(2030,2050,by=10)) +
      scale_fill_manual(values = tech_colors, name = "") +
      theme(strip.background = element_blank(),
            strip.text.y = element_text(angle=-90, size=10),
            strip.text.x = element_text(size=10))
    ggsave(paste0(graph_dir,"/national_annual_", s, "_hvac_elec", suffix_tag, ".jpeg"),
           device="jpeg", width=width_set, height=h, units="in")
  }

  # 3b) Water Heating
  message(paste0("printing water heating ", suffix_tag))
  for (s in c("com","res")) {
    h<-if_else(s=="res",h_2,h_3)
    with_shapes_agg %>%
      group_by(description) %>% filter(sum(TWh) > 1) %>% ungroup() %>%
      filter(end_use == "Water Heating", sector == s) %>%
      ggplot(aes(x=year, y=TWh, fill=description)) +
      geom_area() +
      facet_grid(~ turnover, labeller = labeller(turnover = to_lab, end_use = eu_lab)) +
      scale_y_continuous("TWh",
                         labels = comma_format(),
                         expand = expansion(add=0, mult=c(0,.05))) +
      scale_x_continuous(name="", expand=c(0,0), breaks=seq(2030,2050,by=10)) +
      scale_fill_manual(values = tech_colors, name = "") +
      theme(strip.background = element_blank(),
            strip.text.y = element_text(angle=-90, size=10),
            strip.text.x = element_text(size=10))
    ggsave(paste0(graph_dir,"/national_annual_", s, "_wh_elec", suffix_tag, ".jpeg"),
           device="jpeg", width=width_set, height=h_1, units="in")
  }

  # 3c) Non-HVAC, non-WH
  message(paste0("printing non-mech ", suffix_tag))
  for (s in c("com","res")) {
    w_nonmech <- ifelse(s=="res", (2 + nscen) * 1.8, width_set)
    with_shapes_agg %>%
      group_by(description) %>% filter(sum(TWh) > 1) %>% ungroup() %>%
      filter(!(end_use %in% c("Water Heating","Heating (Equip.)","Cooling (Equip.)","Ventilation")),
             sector == s) %>%
      ggplot(aes(x=year, y=TWh, fill=description)) +
      geom_area() +
      facet_grid(~ turnover, labeller = labeller(turnover = to_lab, end_use = eu_lab)) +
      scale_y_continuous("TWh",
                         labels = comma_format(),
                         expand = expansion(add=0, mult=c(0,.05))) +
      scale_x_continuous(name="", expand=c(0,0), breaks=seq(2030,2050,by=10)) +
      guides(fill = guide_legend(nrow = 12)) +
      scale_fill_manual(values = tech_colors, name = "") +
      theme(strip.background = element_blank(),
            strip.text.y = element_text(angle=-90, size=10),
            strip.text.x = element_text(size=10))
    ggsave(paste0(graph_dir,"/national_annual_", s, "_non-mech_elec", suffix_tag, ".jpeg"),
           device="jpeg", width=w_nonmech, height=h_1, units="in")
  }

  # ----- 4) state x tech type: Heating & Cooling (facets by turnover, example you shared) ---
  message(paste0("printing state heating/cooling ", suffix_tag))
  with_shapes_agg_state <- with_shapes %>%
    filter(reg %in% state_vec) %>%
    group_by(year, reg, end_use, turnover, sector, description) %>%
    summarize(TWh = sum(state_ann_kwh)/1e9, .groups="drop")

  for (s in c("res","com")) {
    for (u in c("Heating (Equip.)","Cooling (Equip.)")) {
      with_shapes_agg_state %>%
        group_by(description) %>% filter(sum(TWh) > 1) %>% ungroup() %>%
        filter(end_use == u, sector == s) %>%
        ggplot(aes(x=year, y=TWh, fill=description)) +
        geom_area() +
        facet_grid(reg ~ turnover,
                   labeller = labeller(turnover = to_lab, end_use = eu_lab),
                   scales = "free") +
        scale_y_continuous("TWh",
                           expand = expansion(add=0, mult=c(0,.05))) +
        scale_x_continuous(name="", expand=c(0,0), breaks=seq(2030,2050,by=10)) +
        scale_fill_manual(values = tech_colors, name = "") +
        theme(strip.background = element_blank(),
              strip.text.y = element_text(angle=-90, size=10),
              strip.text.x = element_text(size=10))
      ggsave(
        paste0(graph_dir,"/state_annual_", s, "_", eu_lab[u], suffix_tag, "_elec.jpeg"),
        device="jpeg", width=width_set, height=state_height, units="in"
      )
    }
  }
}



# master plotting function fossil
.make_split_plots_fossil <- function(df_in, suffix_tag, mm_long_ref, state_vec, to_lab, sec_lab, eu_lab, colors_vec) {
  
  # dynamic sizes for the set
  scen_levels <- levels(df_in$turnover)
  nscen <- length(scen_levels)
  width_set <- (3 + nscen) * 1.8
  state_height <- length(state_vec) * 1.8
  
  # ----- 1a) national, non-Electric by end use -------------------------------------------
  message(paste0("printing national non-electric enduse ", suffix_tag))
  df_in %>% filter(fuel!="Electric") %>%
    group_by(year, sector, end_use, turnover) %>%
    summarize(kwh = sum(state_ann_kwh)/1e9, .groups="drop") %>%
    ggplot(aes(x=year,y=kwh,fill=end_use)) +
    geom_area() +
    facet_grid(sector ~ turnover,
               labeller = labeller(turnover = to_lab, sector = sec_lab)) +
    scale_y_continuous("TWh", labels = comma_format(),
                       expand = expansion(add=0, mult=c(0,.05))) +
    scale_x_continuous(name = "", expand=c(0,0), breaks = seq(2030,2050,by=10)) +
    scale_fill_manual(name = "", labels = eu_lab, values = eu_colors) +
    theme(strip.background = element_blank(),
          strip.text.y = element_text(angle=-90, size=10),
          strip.text.x = element_text(size=10))
  ggsave(paste0(graph_dir,"/national_annual_sector_scenario_eu_fossil", suffix_tag, ".jpeg"),
         device="jpeg", width=width_set, height=h_2, units="in")

  # ----- 1b) national, non-Electric by fuel -------------------------------------------
  message(paste0("printing national non-electric by fuel ", suffix_tag))
  df_in %>% filter(fuel!="Electric") %>%
    group_by(year, sector, fuel, turnover) %>%
    summarize(kwh = sum(state_ann_kwh)/1e9, .groups="drop") %>%
    ggplot(aes(x=year,y=kwh,fill=fuel)) +
    geom_area() +
    facet_grid(sector ~ turnover,
               labeller = labeller(turnover = to_lab, sector = sec_lab)) +
    scale_y_continuous("TWh", labels = comma_format(),
                       expand = expansion(add=0, mult=c(0,.05))) +
    scale_x_continuous(name = "", expand=c(0,0), breaks = seq(2030,2050,by=10)) +
    scale_fill_manual(name = "", labels = eu_lab, values = fuel_colors) +
    theme(strip.background = element_blank(),
          strip.text.y = element_text(angle=-90, size=10),
          strip.text.x = element_text(size=10))
  ggsave(paste0(graph_dir,"/national_annual_sector_scenario_fossil", suffix_tag, ".jpeg"),
         device="jpeg", width=width_set, height=h_2, units="in")
  
  
  # ----- 1c) national, non-Electric by fuel and end use -------------------------------------------
  message(paste0("printing national non-electric enduse ", suffix_tag))
  df_in %>% filter(fuel!="Electric") %>%
    group_by(year, sector, end_use, fuel, turnover) %>%
    summarize(kwh = sum(state_ann_kwh)/1e9, .groups="drop") %>%
    ggplot(aes(x=year,y=kwh,fill=fuel)) +
    geom_area() +
    facet_grid(sector+end_use ~ turnover,
               labeller = labeller(turnover = to_lab, sector = sec_lab)) +
    scale_y_continuous("TWh", labels = comma_format(),
                       expand = expansion(add=0, mult=c(0,.05))) +
    scale_x_continuous(name = "", expand=c(0,0), breaks = seq(2030,2050,by=10)) +
    scale_fill_manual(name = "", labels = eu_lab, values = fuel_colors) +
    theme(strip.background = element_blank(),
          strip.text.y = element_text(angle=-90, size=10),
          strip.text.x = element_text(size=10))
  ggsave(paste0(graph_dir,"/national_annual_sector_scenario_fossil_eu_fuel", suffix_tag, ".jpeg"),
         device="jpeg", width=width_set, height=h_2, units="in")
  
  # ----- 3) national by tech type ---------------------------------------------
  with_shapes <- df_in %>%
    filter(fuel!="Electric") %>%
    left_join(mm_long_ref,
              by=c("meas",
                   "end_use" = "Scout_end_use",
                   "tech_stage",
                   "sector"))
  
  with_shapes_agg <- with_shapes %>%
    group_by(year, end_use, fuel, turnover, sector, description) %>%
    summarize(TWh = sum(state_ann_kwh)/1e9, .groups="drop")
  
  # 3a) HVAC (Cooling/Heating/Ventilation)
  message(paste0("printing hvac fossil ", suffix_tag))
  for (s in c("com","res")) {
    h <- ifelse(s=="res", 5, 5)
    with_shapes_agg %>%
      group_by(description) %>% filter(sum(TWh) > 1) %>% ungroup() %>%
      filter(end_use %in% c("Cooling (Equip.)","Heating (Equip.)","Ventilation"),
             sector == s) %>%
      ggplot(aes(x=year, y=TWh, fill=paste(description,fuel))) +
      geom_area() +
      facet_grid(end_use ~ turnover,
                 labeller = labeller(turnover = to_lab, end_use = eu_lab)) +
      scale_y_continuous("TWh",
                         labels = comma_format(),
                         expand = expansion(add=0, mult=c(0,.05))) +
      scale_x_continuous(name="", expand=c(0,0), breaks=seq(2030,2050,by=10)) +
      scale_fill_manual(values = tech_fuel_colors, name = "") +
      theme(strip.background = element_blank(),
            strip.text.y = element_text(angle=-90, size=10),
            strip.text.x = element_text(size=10))
    ggsave(paste0(graph_dir,"/national_annual_", s, "_hvac_fossil", suffix_tag, ".jpeg"),
           device="jpeg", width=width_set, height=h, units="in")
  }
  
  # 3b) Water Heating
  message(paste0("printing water heating fossil ", suffix_tag))
  for (s in c("com","res")) {
    h<-if_else(s=="res",h_2,h_3)
    with_shapes_agg %>%
      filter(end_use == "Water Heating", sector == s) %>%
      group_by(year,fuel,turnover) %>% summarize(TWh=sum(TWh), .groups="drop") %>%
      ggplot(aes(x=year, y=TWh, fill=fuel)) +
      geom_area() +
      facet_grid( ~ turnover, labeller = labeller(turnover = to_lab, end_use = eu_lab)) +
      scale_y_continuous("TWh",
                         labels = comma_format(),
                         expand = expansion(add=0, mult=c(0,.05))) +
      scale_x_continuous(name="", expand=c(0,0), breaks=seq(2030,2050,by=10)) +
      scale_fill_manual(values = fuel_colors, name = "") +
      theme(strip.background = element_blank(),
            strip.text.y = element_text(angle=-90, size=10),
            strip.text.x = element_text(size=10))
    ggsave(paste0(graph_dir,"/national_annual_", s, "_wh_fossil", suffix_tag, ".jpeg"),
           device="jpeg", width=width_set, height=h_1, units="in")
  }
  
  # 3c) Non-HVAC, non-WH
  message(paste0("printing non-mech fossil ", suffix_tag))
  for (s in c("com","res")) {
    w_nonmech <- ifelse(s=="res", (2 + nscen) * 1.8, width_set)
    with_shapes_agg %>%
      group_by(description,fuel) %>% filter(sum(TWh) > 1) %>% ungroup() %>%
      filter(!(end_use %in% c("Water Heating","Heating (Equip.)","Cooling (Equip.)","Ventilation")),
             sector == s) %>%
      ggplot(aes(x=year, y=TWh, fill=paste(description,fuel))) +
      geom_area() +
      facet_grid( ~ turnover, labeller = labeller(turnover = to_lab)) +
      scale_y_continuous("TWh",
                         labels = comma_format(),
                         expand = expansion(add=0, mult=c(0,.05))) +
      scale_x_continuous(name="", expand=c(0,0), breaks=seq(2030,2050,by=10)) +
      guides(fill = guide_legend(nrow = 12)) +
      scale_fill_manual(values = tech_fuel_colors, name = "") +
      theme(strip.background = element_blank(),
            strip.text.y = element_text(angle=-90, size=10),
            strip.text.x = element_text(size=10))
    ggsave(paste0(graph_dir,"/national_annual_", s, "_non-mech_fossil", suffix_tag, ".jpeg"),
           device="jpeg", width=w_nonmech, height=h_1, units="in")
  }
}

# ---- run all three sets -------------------------------------------------------
wide_S1 <- .make_factor(wide, set1_codes)
wide_S2 <- .make_factor(wide, set2_codes)
wide_all <- .make_factor(wide, setall_codes)

.make_split_plots_for(wide_S1, "_S1", mm_long, states, to_wrap, sec, eu, colors)
.make_split_plots_for(wide_S2, "_S2", mm_long, states, to_wrap, sec, eu, colors)
.make_split_plots_for(wide_all, "", mm_long, states, to_wrap, sec, eu, colors)
.make_split_plots_fossil(wide_all, "", mm_long, states, to_wrap, sec, eu, colors)

# restore previous working directory, otherwise will mess up python script calls
setwd("../")
