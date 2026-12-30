import type { City, PlaceChoice, Region, SearchCity } from './api';
import type { SavedReading } from './storage';

export interface PlaceResultsData {
  cities: City[];
  capitals: SearchCity[];
  recent: PlaceChoice[];
  saved: PlaceChoice[];
  found: SearchCity[];
  searching: boolean;
  message: string;
  chosen?: string;
  gps: boolean;
  region: Region | '';
  regionMessage: string;
  readings: Record<string, SavedReading>;
  refreshingCities: boolean;
}

export function createPlaceResults(initial: PlaceResultsData) {
  let data = $state.raw(initial);
  return {
    get data() {
      return data;
    },
    update(next: PlaceResultsData) {
      data = next;
    },
  };
}
