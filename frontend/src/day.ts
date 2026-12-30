import type { Day } from './api';
import { cond, en, enValue, fmtT, num, shortDir, t, tf, windUnit, windValue } from './locale';

export function dayParts(day: Day | null) {
  return (day?.parts || []).map(p => {
    const bits = [];
    if (p.wind_ms != null) {
      // Gusts ride along with the wind rather than getting a cell of their
      // own: "3 м/с, порывы до 8" is one fact about how it will feel outside, and
      // the gust alone means nothing without the speed beside it.
      const gust =
        p.wind_gust_ms != null && p.wind_gust_ms > p.wind_ms ? ', ' + tf('gustsTo', windValue(p.wind_gust_ms)) : '';
      bits.push(`${windValue(p.wind_ms)} ${windUnit()}${gust}${p.wind_dir ? ', ' + shortDir(p.wind_dir) : ''}`);
    } else if (p.wind_dir === 'штиль') {
      // Gismeteo publishes a direction of «штиль» and *no speed at all* for
      // a calm part of the day. Gating the whole cell on the speed dropped
      // the one reading that says something -- the row simply lost its wind.
      bits.push(shortDir('штиль'));
    }
    if (p.precip_mm) bits.push(num(p.precip_mm) + ' ' + t('mm'));
    // No humidity or pressure: a bare "91%" under «Небольшой дождь» read as
    // its chance, and 744/745/745/745 says nothing about a morning.
    const feels =
      p.feels_like_c != null && (p.temp_c == null || fmtT(p.feels_like_c) !== fmtT(p.temp_c))
        ? tf('feels', fmtT(p.feels_like_c))
        : '';
    return {
      name: en(p.name),
      icon: p.icon,
      temperature: fmtT(p.temp_c),
      condition: cond(p),
      note: [...bits, feels]
        .filter(Boolean)
        .map(bit => bit.replace(/ /g, '\u00a0'))
        .join(' · '),
    };
  });
}

export function dayMetrics(day: Day | null) {
  const rows: { key: string; value: string | number; unit?: string }[] = [];
  if (!day) return rows;
  const add = (key: string, value?: string | number | null, unit?: string) => {
    if (value != null && value !== '') rows.push({ key, value, unit });
  };
  const range = (a: number | null, b: number | null) =>
    a == null || b == null || a === b ? (a == null ? b : a) : `${a}–${b}`;

  if (day.feels_min_c != null || day.feels_max_c != null) {
    add(
      t('feelsRange'),
      day.feels_min_c != null && day.feels_max_c != null
        ? `${fmtT(day.feels_min_c)} … ${fmtT(day.feels_max_c)}`
        : fmtT(day.feels_max_c != null ? day.feels_max_c : day.feels_min_c)
    );
  }
  if (day.avg_temp_c != null) add(t('avg'), fmtT(day.avg_temp_c));
  // Unit immediately after the number, direction after the unit. Written the
  // other way round it reads "3 З м/с", and Cyrillic З next to a digit is a 3
  // at a glance -- the cell said "3 3 м/с" and I had to look twice.
  if (day.wind_ms != null) {
    add(t('wind'), windValue(day.wind_ms), ` ${windUnit()}${day.wind_dir ? ', ' + shortDir(day.wind_dir) : ''}`);
  } else if (day.wind_dir) {
    add(t('wind'), shortDir(day.wind_dir));
  }
  if (day.wind_gust_ms != null) add(t('gusts'), windValue(day.wind_gust_ms), ' ' + windUnit());
  if (day.humidity_pct != null) add(t('humidity'), Math.round(day.humidity_pct), '%');
  const p = range(
    day.pressure_min_mmhg != null ? Math.round(day.pressure_min_mmhg) : null,
    day.pressure_max_mmhg != null ? Math.round(day.pressure_max_mmhg) : null
  );
  if (p != null) add(t('pressure'), p, ' ' + t('mmHg'));
  if (day.precip_mm != null) add(t('precip'), num(day.precip_mm), ' ' + t('mm'));
  if (day.precip_prob != null) add(t('precipProb'), Math.round(day.precip_prob), '%');
  if (day.snow_cm) add(t('snow'), num(day.snow_cm), ' ' + t('cm'));
  if (day.snow_depth_cm) add(t('snowDepth'), num(day.snow_depth_cm), ' ' + t('cm'));
  if (day.uv_index != null) add(t('uv'), num(day.uv_index));
  if (day.kp_index != null) add(t('kp'), num(day.kp_index), ' Kp');
  if (day.water_temp_c != null) add(t('water'), fmtT(day.water_temp_c));
  if (day.sunrise) add(t('sunrise'), day.sunrise);
  if (day.sunset) add(t('sunset'), day.sunset);
  if (day.daylight) add(t('daylight'), enValue('daylight', day.daylight));
  if (day.magnetic) add(t('magnetic'), enValue('magnetic', day.magnetic));
  return rows;
}
