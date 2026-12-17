if (basename(getwd()) != "R") {
    setwd("R")
}

#install the packages if they're not already installed
packages <- c("tidyverse", "scales", "cowplot", "maps", "mapdata", "colorspace")
install.packages(setdiff(packages, rownames(installed.packages())))

library(tidyverse)
library(scales)
library(cowplot)
library(maps)
library(mapdata)
library(colorspace)

theme_set(theme_bw())


# BSS results created by SQL queries --------------------------------------

# the data frame names are analogous to the names of the SQL queries that created them

input_dir <- "generated_csvs" #directory where the csvs are stored
filename_prefix <- ""
graph_dir <- "graphs/county_hourly" #directory where the graphs will be written
dir.create(file.path(graph_dir, "example_by_month"), recursive = TRUE, showWarnings = FALSE)

# scenarios
# v1: scenarios<-c("aeo", "ref", "fossil", "state", "accel", "brk", "dual_switch", "high_switch", "min_switch")
scenarios<-c("aeo", "ref", "fossil", "first_cost", "agg", "agg_elec", "agg_elec_dual", "agg_elec_hdc", "agg_neutral")
# scenario to get the baseline (AEO 2023) data from
scenario_for_baseline <- "aeo"

county_ann_eu<-data.frame()
county_share_winter<-data.frame()
county_peak_hr<-data.frame()
county_monthly_maxes<-data.frame()
county_hourly_examples_list <- list()

for (scen in scenarios){
  if (scen==scenario_for_baseline){
    county_ann_eu<-bind_rows(county_ann_eu,read_csv(paste0(input_dir,"/",scen,"_county_ann_eu.csv")))
    county_peak_hr<-bind_rows(county_peak_hr,read_csv(paste0(input_dir,"/",scen,"_county_peak_hour.csv")))
    county_share_winter<-bind_rows(county_share_winter,read_csv(paste0(input_dir,"/",scen,"_county_share_winter.csv")))
    county_monthly_maxes<-bind_rows(county_monthly_maxes,read_csv(paste0(input_dir,"/",scen,"_county_monthly_maxes.csv")))
    county_hourly_examples_list[[scen]]<-read_csv(paste0(input_dir,"/",filename_prefix,scen,"_county_hourly_examples_60_days.csv"))
  } else{
    county_ann_eu<-bind_rows(county_ann_eu,read_csv(paste0(input_dir,"/",scen,"_county_ann_eu.csv"))%>% filter(turnover!="baseline"))
    county_peak_hr<-bind_rows(county_peak_hr,read_csv(paste0(input_dir,"/",scen,"_county_peak_hour.csv"))%>% filter(turnover!="baseline"))
    county_share_winter<-bind_rows(county_share_winter,read_csv(paste0(input_dir,"/",scen,"_county_share_winter.csv"))%>% filter(turnover!="baseline"))
    county_monthly_maxes<-bind_rows(county_monthly_maxes,read_csv(paste0(input_dir,"/",scen,"_county_monthly_maxes.csv"))%>% filter(turnover!="baseline"))
    county_hourly_examples_list[[scen]]<-read_csv(paste0(input_dir,"/",filename_prefix,scen,"_county_hourly_examples_60_days.csv"))
  }
}


# map data ----------------------------------------------------------------


#shape files for counties 
county_map<-map_data("county") %>% filter(region!="hawaii")

# for mapping of county designations, population
geo_counties<-read_csv("../map_meas/emm_county_map.csv") %>% filter(subregion!="yellowstone national") #we don't need 2 yellowstones


# for labeling ---------------------------------------------------------------

# scenario labels (to, to_wrap) are shared with annual_graphs.R
source("scenario_labels.R")
# sector
s_label<-c(com="Commercial",res="Residential",all="All Buildings")
# end uses
eu<-c(`Computers and Electronics`="Computers and Electronics",Cooking="Cooking",`Cooling (Equip.)`="Cooling",`Heating (Equip.)`="Heating",Lighting="Lighting",Other="Other",Refrigeration="Refrigeration",Ventilation="Ventilation",`Water Heating`="Water Heating")


#fill colors for end use annual graphs
colors<-c("#e41a1c","#fbb4ae","#377eb8","#b3cde3","#4daf4a","#ccebc5","#984ea3","#decbe4","#ff7f00","#fed9a6","#ffee33","#ffffcc","#a65628","#e5d8bd","#f781bf","#fddaec","#999999","#f2f2f2")
#for % change in energy and peak
color_interp_raw <- gradient_n_pal(colours = c("#2A7062","#80cdc1", "#f5f5f5", "#dfc27d", "#bf812d", "#8c510a","#583A17", "black"),
                               values = c(-1, -.25, 0, .25, .5, 1,3,20), space = "Lab")
# clamp to the palette range so values beyond +2000% get the darkest color
# instead of NA (which draws as white, i.e. looks like missing data)
color_interp <- function(x) color_interp_raw(squish(x, range = c(-1, 20)))

#for top hrs and winter/summer ratio 
diverg<-c("#9e3d22","#e36621","#fcad52","#ffffff","#95c5e1","#5b8fbc","#2b5c8a")
#for top 100 hrs maps
diverg_tophours_interp<-gradient_n_pal(colours=diverg,
                              values=seq(0,1,length.out = 7),space="Lab")
#for winter/summer ratio
diverg_ratio <- gradient_n_pal(colours = diverg, 
                               values = seq(-.9,.9,length.out = 7), space = "Lab")

#function to round a number to the closest __
round_any<-function(x, accuracy, f=round){f(x/ accuracy) * accuracy}


#sample sizes and county names
ns<-read_csv("../map_meas/resstock_ns.csv")


#order the scenarios
county_ann_eu<-county_ann_eu %>% mutate(turnover=factor(turnover,levels=c("baseline",names(to[scenarios])),ordered=T))
county_share_winter<-county_share_winter %>% mutate(turnover=factor(turnover,levels=c("baseline",names(to[scenarios])),ordered=T))
county_peak_hr<-county_peak_hr %>% mutate(turnover=factor(turnover,levels=c("baseline",names(to[scenarios])),ordered=T))
county_monthly_maxes<-county_monthly_maxes %>% mutate(turnover=factor(turnover,levels=c("baseline",names(to[scenarios])),ordered=T))

# choose scenarios to plot ----------------------------------------------
filename_prefix <- ""
scen_filtered<-c("baseline", scenarios)

# scen_filtered<-c("aeo","ref","fossil","state","accel","brk")
# scen_filtered<-c("aeo","ref","state","brk","min_switch","dual_switch")
# scen_filtered<-c("aeo","min_switch","dual_switch","high_switch")

# filename_prefix <- paste(c(scen_filtered,"_"),collapse="_")

#width for annual graphs changes based on number of scenarios
width<-(1+length(scen_filtered))*1.8


# map with histogram - functions -----------------------------------------------------------------

# Function to create main and inset plots
create_plot_pair <- function(data,label) {
  list(
    main = county_map %>% ggplot()+
      geom_polygon(data = data%>%
                     full_join(geo_counties,by=c("in.county"="stock.county"),relationship="many-to-many") %>%
                     full_join(county_map,by=c("region","subregion"),relationship="many-to-many") %>%
                     filter(!is.na(turnover)),
                   mapping = aes(x = long, y = lat, group = group,fill=fill_color),color=NA) +
      coord_map("conic", lat0 = 30,xlim = c(-66.95,-124.67),ylim=c(49.38,25.84))+
      scale_fill_identity() +
      theme(panel.grid = element_blank(),axis.title = element_blank(),axis.line = element_blank(),axis.text = element_blank(),axis.ticks = element_blank(),panel.border = element_rect(color=NA),
            axis.ticks.length = unit(0, "pt"), #length of tick marks
            legend.position = "none",
            panel.background = element_rect(fill="white",color=NA),
            panel.grid.major = element_blank(),
            panel.grid.minor = element_blank(),
            plot.background = element_rect(fill="white",color=NA),
            plot.margin = unit(c(0,0,0,0),"mm")),
    inset = data %>%
      mutate(percent_binned=if_else(percent_change>3,3,round_any(percent_change,.1)),
             fill_color=color_interp(percent_binned))%>%
      ggplot(aes(x=percent_binned,fill=fill_color))+
      geom_bar(stat="count",color="gray20")+
      scale_fill_identity() +
      scale_x_continuous(labels=percent_format(),limits=c(-1,3.05),expand=expansion(add=0,mult=c(0,.05)))+
      scale_y_continuous(n.breaks=3,expand=expansion(add=0,mult=c(0,.05)))+
      ggtitle(str_replace_all(label,pattern = "\n",replacement = " "))+
      theme(panel.grid.minor.y = element_blank(),axis.title = element_blank(),plot.margin=margin(t = 0, b = 0, l = 0, r = 0),
            plot.title.position = "plot",
            plot.title = element_text(hjust=0))
  )
}


# function to combine and format the map and histogram plots

plot_map_hist<-function(data_list){
  nice_labels <- setNames(
    purrr::map_chr(names(data_list), ~ {
      parts <- str_split(.x, "\\.", n = 2)[[1]]
      turnover_label <- to[parts[1]]
      subset_label <- c(eu, s_label)[parts[2]]
      paste(na.omit(c(turnover_label, subset_label)), collapse = " - ")
    }),
    names(data_list)
  )
  # Now create plots using those labels
  plot_pairs <- purrr::imap(data_list, ~ {
    label <- nice_labels[.y]
    create_plot_pair(.x, label = label)
  })
  combined_plots <- purrr::map(plot_pairs, ~
                                 plot_grid(.x$main,
                                           plot_grid(NULL, .x$inset, NULL, rel_widths = c(1, 4, 1), ncol = 3),
                                           rel_heights = c(3, 1), rel_widths = c(5, 4), ncol = 1, align="v")
  )
  nrows <- if_else(sum(str_detect(names(data_list), pattern = "\\.")) >= 1, 2, 1)
  return(plot_grid(plotlist = combined_plots, nrow = nrows))
}


# saves one map+histogram figure for an already-aggregated (single fuel, or
# summed-across-fuel) county_ann_kwh data frame
save_county_change_map <- function(aggregated, split_cols, filename, plottitle, height){
  if(nrow(aggregated) == 0) return(invisible(NULL))
  annual_county_change <- aggregated %>%
    filter(year %in% c(2026,2050)) %>%
    pivot_wider(names_from=year,values_from=county_ann_kwh) %>%
    mutate(percent_change=`2050`/`2026`-1,
           fill_color=color_interp(percent_change))
  datasets <- split(annual_county_change, annual_county_change[split_cols], drop=T)

  p<-plot_map_hist(datasets)
  ggsave(paste0(graph_dir,"/",filename_prefix,filename,".jpg"),
         plot_grid(ggdraw()+draw_text(plottitle,x=.5,y=.5,vjust=.5,hjust=.5),p,nrow = 2,rel_heights = c(.3,1)),
         width=length(scen_filtered)*4,height=height,units="in",bg = "white")
}

# builds and saves the total-energy (summed across fuel) map plus one
# additional map per fuel, filtered to that fuel only
save_energy_change_maps <- function(base_data, group_cols, split_cols, filename_base, title_base, height){
  aggregated <- base_data %>%
    group_by(across(all_of(c("turnover","in.state","in.county","year",group_cols)))) %>%
    summarize(county_ann_kwh=sum(county_ann_kwh), .groups="drop")
  save_county_change_map(aggregated, split_cols, filename_base, title_base, height)

  for (f in sort(unique(base_data$fuel))){
    aggregated_fuel <- base_data %>%
      filter(fuel==f) %>%
      group_by(across(all_of(c("turnover","in.state","in.county","year",group_cols)))) %>%
      summarize(county_ann_kwh=sum(county_ann_kwh), .groups="drop")
    fuel_slug <- str_to_lower(str_replace_all(f, "[^A-Za-z0-9]+", "_"))
    save_county_change_map(aggregated_fuel, split_cols,
                            paste0(filename_base,"_",fuel_slug),
                            paste0(title_base," (",f,")"),
                            height)
  }
}


# map with histogram - plot % changes! ----------------------------------------------

# percent change in annual energy (all fuels, plus one map per fuel)
# by turnover
base_all<-county_ann_eu %>%
  filter(turnover %in% scen_filtered)
save_energy_change_maps(base_all, group_cols=character(0), split_cols="turnover",
                         filename_base="county_map_ann_2050vs2026_all",
                         title_base="Change in Building Energy: 2026 to 2050",
                         height=4)


# by turnover, 50+ RS samples
base_all_50plus<-county_ann_eu %>%
  filter(turnover %in% scen_filtered) %>%
  right_join(ns %>% filter(n>=50),by="in.county")
save_energy_change_maps(base_all_50plus, group_cols=character(0), split_cols="turnover",
                         filename_base="county_map_ann_2050vs2026_all_50plus",
                         title_base="Change in Building Energy: 2026 to 2050\nCounties with 50+ ResStock Samples",
                         height=4)


# by turnover and sector
base_sector<-county_ann_eu %>%
  filter(turnover %in% scen_filtered)
save_energy_change_maps(base_sector, group_cols="sector", split_cols=c("turnover","sector"),
                         filename_base="county_map_ann_2050vs2026_sector",
                         title_base="Change in Building Energy: 2026 to 2050",
                         height=7)


# res HVAC by turnover
base_res_hvac<-county_ann_eu %>%
  filter(sector=="res",end_use %in% c("Heating (Equip.)","Cooling (Equip.)"),
         turnover %in% scen_filtered)
save_energy_change_maps(base_res_hvac, group_cols="end_use", split_cols=c("turnover","end_use"),
                         filename_base="county_map_ann_2050vs2026_res_hvac",
                         title_base="Change in Residential HVAC Energy: 2026 to 2050",
                         height=7)


# com HVAC by turnover
base_com_hvac<-county_ann_eu %>%
  filter(sector=="com",end_use %in% c("Heating (Equip.)","Cooling (Equip.)"),
         turnover %in% scen_filtered)
save_energy_change_maps(base_com_hvac, group_cols="end_use", split_cols=c("turnover","end_use"),
                         filename_base="county_map_ann_2050vs2026_com_hvac",
                         title_base="Change in Commercial Heating and Cooling Energy: 2026 to 2050",
                         height=7)


# percent change in peak demand
# by turnover
peak_change<-county_peak_hr %>%
  filter(turnover %in% scen_filtered) %>%
  mutate(fill_color=color_interp(percent_change))
filename<-"county_map_peak_2050vs2026_all"
plottitle<-"Change in Building Peak Electricity: 2026 to 2050"
datasets <- split(peak_change, list(droplevels(peak_change$turnover)), drop=T)
p<-plot_map_hist(datasets)
ggsave(paste0(graph_dir,"/",filename_prefix,filename,".jpg"),
       plot_grid(ggdraw()+draw_text(plottitle,x=.5,y=.5,vjust=.5,hjust=.5),p,nrow = 2,rel_heights = c(.05,1)),
       width=length(scen_filtered)*4,height=4,units="in",bg = "white")

# top 100 hours - map and histogram of share in the winter -----------------------------------------------------------


top100_map<- county_share_winter %>%
  filter(turnover %in% scen_filtered) %>%
  left_join(geo_counties %>% select(stock.county,subregion,region,population),by=c("in.county"="stock.county"),relationship="many-to-many") %>%
  full_join(county_map,by=c("region","subregion"),relationship="many-to-many") %>%
  filter(!is.na(turnover),!is.na(year)) 


p100<-county_map %>% ggplot()+
  geom_polygon(data = top100_map , 
               mapping = aes(x = long, y = lat, group = group,fill=share_winter),color=NA) +
  coord_map("conic", lat0 = 30)+
  scale_fill_gradientn(colors=diverg,name="",labels=percent_format())+
  theme(panel.grid = element_blank(),axis.title = element_blank(),axis.line = element_blank(),axis.text = element_blank(),axis.ticks = element_blank(),panel.border = element_blank(),
        panel.background = element_blank(),
        legend.position="bottom",legend.key.width = unit(1,"in"),
        panel.spacing = unit(0, "in"),
        strip.background = element_blank(),strip.text.y = element_text(angle=-90,size=10),strip.text.x = element_text(size=10))+
  facet_grid(year~turnover,labeller = labeller(turnover=to_wrap))+
  ggtitle("Share of Top 100 Hours in the Winter")
save_plot(paste0(graph_dir,"/",filename_prefix,"county_100_hrs_share.jpg"), p100, base_height = 6, base_width = 1.6*length(scen_filtered),bg="white")

p100_hist<-county_share_winter %>%
  filter(turnover %in% scen_filtered) %>%
  mutate(percent_binned=round_any(share_winter,.05),
         fill_color=diverg_tophours_interp(percent_binned))%>%
  ggplot(aes(x=percent_binned,y=after_stat(count/3107),fill=fill_color))+
  geom_bar()+
  scale_fill_identity() +
  facet_grid(year~turnover,labeller = labeller(turnover=to_wrap))+
  scale_x_continuous(labels=percent_format())+
  scale_y_continuous(n.breaks=4,expand=expansion(add=0,mult=c(0,.05)),labels=percent_format())+
  theme(panel.grid.minor.y = element_blank(),axis.title = element_blank(),plot.margin=margin(b = 0),
        strip.background = element_blank(),strip.text.y = element_text(angle=-90,size=10),strip.text.x = element_text(size=10))+
  ggtitle("Share of Top 100 Hours in the Winter")
save_plot(paste0(graph_dir,"/",filename_prefix,"county_100_hrs_share_hist.jpg"), p100_hist, base_height = 6, base_width = 1.6*length(scen_filtered),bg="white")



# winter to summer ratio - map and histogram --------------------------------------------------


peak_ratio<-county_monthly_maxes %>%
  filter(turnover %in% scen_filtered) %>%
  mutate(month=month(timestamp_hour),season=case_when(month %in% 5:9 ~ "Summer", month %in% c(11,12,1,2) ~ "Winter", TRUE ~ "Shoulder")) %>%
  group_by(in.county,turnover,year,season) %>% filter(county_total_hourly_kwh==max(county_total_hourly_kwh)) %>%
  select(in.county,turnover,in.state,year,season,county_total_hourly_kwh) %>%
  pivot_wider(names_from=season,values_from=county_total_hourly_kwh) %>%
  mutate(winter_to_summer=Winter/Summer,log_winter_to_summer=log10(winter_to_summer))

peak_ratio_map<- peak_ratio %>% 
  left_join(geo_counties %>% select(stock.county,subregion,region,population),by=c("in.county"="stock.county"),relationship="many-to-many") %>%
  full_join(county_map,by=c("region","subregion"),relationship="many-to-many") %>%
  filter(!is.na(turnover),!is.na(year))


ratio_map<-county_map %>% ggplot()+
  geom_polygon(data = peak_ratio_map , 
               mapping = aes(x = long, y = lat, group = group,fill=log_winter_to_summer),color=NA) +
  coord_map("conic", lat0 = 30)+
  scale_fill_gradientn(colors=diverg,name="",labels=function(x) round(10^x, 2),limits=c(-.9,.9),breaks=c(-1,-.6,-.3,0,.3,.6,1))+
  theme(panel.grid = element_blank(),axis.title = element_blank(),axis.line = element_blank(),axis.text = element_blank(),axis.ticks = element_blank(),panel.border = element_blank(),
        panel.background = element_blank(),
        legend.position="bottom",legend.key.width = unit(1,"in"),
        panel.spacing = unit(0, "in"),
        strip.background = element_blank(),strip.text.y = element_text(angle=-90,size=10),strip.text.x = element_text(size=10))+
  facet_grid(year~turnover,labeller = labeller(turnover=to_wrap))+
  ggtitle("Ratio of Winter Peak to Summer Peak")
save_plot(paste0(graph_dir,"/",filename_prefix,"county_peak_ratio.jpg"),ratio_map,base_height = 6, base_width = 1.6*length(scen_filtered),bg="white")


ratio_hist<-peak_ratio %>% 
  filter(turnover %in% scen_filtered) %>%
  mutate(log_ratio_binned=round_any(log_winter_to_summer,.02),
         fill_color=diverg_ratio(log_ratio_binned))%>%
  ggplot(aes(x=log_ratio_binned,y=after_stat(count/3107),fill=fill_color))+
  geom_vline(xintercept=0,color="gray50")+
  geom_bar(stat="count")+
  scale_fill_identity() +
  facet_grid(year~turnover,labeller = labeller(turnover=to_wrap))+
  scale_x_continuous(labels= function(x) round(10^x, 2))+
  coord_cartesian(xlim=c(log10(.25),log10(4)))+
  scale_y_continuous(n.breaks=4,expand=expansion(add=0,mult=c(0,.05)),labels=percent_format())+
  theme(panel.grid.minor.y = element_blank(),axis.title = element_blank(),plot.margin=margin(b = 0),
        strip.background = element_blank(),strip.text.y = element_text(angle=-90,size=12),strip.text.x = element_text(size=12))+
  ggtitle("Ratio of Winter Peak to Summer Peak")
save_plot(paste0(graph_dir,"/",filename_prefix,"county_peak_ratio_hist.jpg"),ratio_hist,base_height = 6, base_width = 1.6*length(scen_filtered),bg="white",base_asp = 2)


# example counties - peak day line plots --------------------------------------------------------

for (i in 1:length(county_hourly_examples_list)){
  with_ex_labels<-county_hourly_examples_list[[i]]%>% 
    filter(peak_source_turnover!="baseline",day_type=="monthly_peak_day") %>%
    distinct() %>%  # drops repeated identical rows for a county that is an example of two types
    left_join(ns %>% select(in.county,county_name),by="in.county") %>%
    mutate(example_label=paste0(example_type,": ",county_name),
           day_of_month=day(date))
  maxes<-with_ex_labels %>% filter(turnover!="baseline") %>%
    group_by(year,in.county,example_label) %>%
    filter(county_hourly_kwh==max(county_hourly_kwh)) %>% ungroup()
  day_labels<-with_ex_labels %>% 
    right_join(maxes %>% select(year, date, example_label, in.county),by=c("year", "date", "example_label", "in.county")) %>%
    select(in.county,year,month,day_of_month,example_label,turnover) %>% unique() %>%
    mutate(day_label=paste(month,day_of_month,sep="/"),x=if_else(year==2026,3,13))
  psample<-with_ex_labels %>% 
    right_join(maxes %>% select(year, date, example_label, in.county),by=c("year", "date", "example_label", "in.county")) %>%
    mutate(turnover=factor(turnover,levels=c("baseline",names(to[scenarios])),ordered=T)) %>%
    ggplot(aes(color=factor(year)))+
    geom_line(aes(x=hour_of_day,y=county_hourly_kwh/1000,linetype=turnover))+
    xlab("Hour ending (EST)")+
    geom_text(data=day_labels,y=-Inf,vjust=-.5,aes(x=x,label=day_label),show.legend = F,size=8) +
    scale_y_continuous(name="MWh",labels=comma_format(),limits=c(0,NA))+
    scale_color_brewer(name="",palette = "Dark2")+
    scale_linetype(name="",labels=to)+
    facet_wrap(~example_label,scales="free",ncol=2)+
    ggtitle("Day with the Peak Hour")
  save_plot(paste0(graph_dir,"/example_peak_days_",names(county_hourly_examples_list)[i],".jpg"),psample,base_height = 18,base_width = 8,bg="white")
}

# example counties - summer and winter peak day line plots ----------------------------------------
# The annual peak day can be in summer in one year and in winter in another, which mixes seasons
# when comparing years. These plots pick the peak day separately within each season, so each
# comparison stays within one season. Seasons match county_share_winter.sql.

seasons <- list(Summer = 5:9, Winter = c(11, 12, 1, 2))
season_labels <- c(Summer = "Summer (May-Sep)", Winter = "Winter (Nov-Feb)")

for (i in 1:length(county_hourly_examples_list)){
  scen <- names(county_hourly_examples_list)[i]
  with_ex_labels<-county_hourly_examples_list[[i]]%>%
    filter(peak_source_turnover!="baseline",day_type=="monthly_peak_day") %>%
    distinct() %>%  # drops repeated identical rows for a county that is an example of two types
    left_join(ns %>% select(in.county,county_name),by="in.county") %>%
    mutate(example_label=paste0(example_type,": ",county_name),
           day_of_month=day(date))
  seasonal<-bind_rows(lapply(names(seasons), function(s)
    with_ex_labels %>% filter(month %in% seasons[[s]]) %>% mutate(season=s)))
  # the scenario's highest hour within each season picks that season's peak day
  maxes<-seasonal %>% filter(turnover!="baseline") %>%
    group_by(season,year,in.county,example_label) %>%
    filter(county_hourly_kwh==max(county_hourly_kwh)) %>% slice(1) %>% ungroup() %>%
    select(season, year, date, example_label, in.county)
  peak_days<-seasonal %>%
    inner_join(maxes,by=c("season","year", "date", "example_label", "in.county"))
  day_labels<-peak_days %>%
    select(season,in.county,year,month,day_of_month,example_label) %>% unique() %>%
    mutate(day_label=paste(month,day_of_month,sep="/"),x=if_else(year==min(year),3,13))
  # two slide-sized figures per scenario, 6 counties each: summer on the top row, winter on the
  # bottom row; geom_blank gives each county the same y range in both seasons
  county_ymax<-peak_days %>% group_by(example_label) %>%
    summarize(ymax=max(county_hourly_kwh)/1000,.groups="drop")
  county_groups<-split(sort(unique(peak_days$example_label)),
                       ceiling(seq_along(sort(unique(peak_days$example_label)))/6))
  for (g in seq_along(county_groups)){
    labs_g<-county_groups[[g]]
    blank_g<-county_ymax %>% filter(example_label %in% labs_g) %>%
      crossing(season=names(seasons)) %>% mutate(hour_of_day=12)
    pseason<-peak_days %>% filter(example_label %in% labs_g) %>%
      mutate(turnover=factor(turnover,levels=c("baseline",names(to[scenarios])),ordered=T)) %>%
      ggplot(aes(color=factor(year)))+
      geom_line(aes(x=hour_of_day,y=county_hourly_kwh/1000,linetype=turnover))+
      geom_blank(data=blank_g,aes(x=hour_of_day,y=ymax),inherit.aes=FALSE)+
      geom_text(data=day_labels %>% filter(example_label %in% labs_g),
                y=-Inf,vjust=-.5,aes(x=x,label=day_label),show.legend = F,size=4) +
      scale_x_continuous(name="Hour ending (EST)",breaks=c(0,6,12,18,24))+
      scale_y_continuous(name="MWh",labels=comma_format(),limits=c(0,NA))+
      scale_color_brewer(name="",palette = "Dark2")+
      scale_linetype(name="",labels=to)+
      facet_wrap(~season+example_label,nrow=2,scales="free_y",
                 labeller=labeller(season=season_labels,example_label=label_wrap_gen(22)))+
      theme(legend.position="bottom",strip.background=element_blank())+
      ggtitle(paste0(to[scen],": Summer and Winter Peak Days"),
              subtitle="Day with the scenario's peak hour in each season. Labels show the day (month/day, 2018 weather) for each year.")
    save_plot(paste0(graph_dir,"/example_peak_days_by_season_",scen,"_",g,".jpg"),pseason,
              base_height = 7,base_width = 16,bg="white")

    # same peak days, scenario only, split into residential and commercial load
    # (needs res_hourly_kwh and com_hourly_kwh, added to the examples CSVs in Dec 2026)
    if (all(c("res_hourly_kwh","com_hourly_kwh") %in% names(peak_days))){
      psector<-peak_days %>% filter(example_label %in% labs_g, turnover!="baseline") %>%
        select(season,example_label,year,hour_of_day,
               Total=county_hourly_kwh,Residential=res_hourly_kwh,Commercial=com_hourly_kwh) %>%
        pivot_longer(c(Total,Residential,Commercial),names_to="component",values_to="kwh") %>%
        mutate(component=factor(component,levels=c("Total","Residential","Commercial"))) %>%
        ggplot(aes(x=hour_of_day,y=kwh/1000,color=component,linetype=factor(year)))+
        geom_line()+
        geom_blank(data=blank_g,aes(x=hour_of_day,y=ymax),inherit.aes=FALSE)+
        geom_text(data=day_labels %>% filter(example_label %in% labs_g),
                  y=-Inf,vjust=-.5,aes(x=x,label=day_label,linetype=NULL),color="grey30",
                  show.legend = F,size=4) +
        scale_x_continuous(name="Hour ending (EST)",breaks=c(0,6,12,18,24))+
        scale_y_continuous(name="MWh",labels=comma_format(),limits=c(0,NA))+
        scale_color_manual(name="",values=c(Total="black",Residential="#1b9e77",Commercial="#7570b3"))+
        scale_linetype_manual(name="",values=c("solid","22"))+
        facet_wrap(~season+example_label,nrow=2,scales="free_y",
                   labeller=labeller(season=season_labels,example_label=label_wrap_gen(22)))+
        theme(legend.position="bottom",strip.background=element_blank())+
        ggtitle(paste0(to[scen],": Residential and Commercial Load on Summer and Winter Peak Days"),
                subtitle="Same days as the seasonal peak-day plots (left label: first year, right label: last year).")
      save_plot(paste0(graph_dir,"/example_peak_days_by_season_sector_",scen,"_",g,".jpg"),psector,
                base_height = 7,base_width = 16,bg="white")
    }
  }
}

# example counties - monthly line plots --------------------------------------------------------

example_labels<-county_hourly_examples_list[[i]]%>% select(in.county,example_type) %>% unique() %>%
  left_join(ns %>% select(in.county,county_name),by="in.county") %>%
  mutate(example_label=paste0(example_type,": ",county_name))

for (i in 1:length(county_hourly_examples_list)){
  for (cty in unique(county_hourly_examples_list[[i]]$in.county)){
    monthly_examples<-county_hourly_examples_list[[i]] %>%
      filter(in.county==cty, (peak_source_turnover!="baseline" | is.na(peak_source_turnover)), turnover!="baseline") %>%
      # a county that is an example of two types (e.g. Cold and Large decrease) has identical rows for each
      distinct(year,month,hour_of_day,turnover,day_type,.keep_all=TRUE) %>%
      pivot_wider(names_from="day_type",values_from="county_hourly_kwh",id_cols=c("year","month","hour_of_day","turnover")) %>%
      ggplot(aes(x=hour_of_day))+
      geom_ribbon(aes(ymin=monthly_min_peak_day/1000,ymax=monthly_peak_day/1000,fill=factor(year)),alpha=.4)+
      geom_line(aes(y=monthly_mean/1000,color=factor(year)))+
      xlab("Hour ending (EST)")+
      scale_y_continuous(name="MWh",labels=comma_format(),limits=c(0,NA))+
      scale_color_brewer(name="",palette = "Dark2")+
      scale_fill_brewer(name="",palette = "Dark2")+
      facet_wrap(~month)+
      ggtitle(paste0(to[names(county_hourly_examples_list)[[i]]],": Mean, Day with Highest Peak, Day with Lowest Peak by Month"),
              subtitle = (example_labels %>% filter(in.county==cty))$example_label)
    save_plot(paste0(graph_dir,"/example_by_month/",names(county_hourly_examples_list)[i],"_",(example_labels %>% filter(in.county==cty))$county_name,".jpg"),
              monthly_examples,base_height = 7,base_width = 8,bg="white")
  }
}
setwd("../")
