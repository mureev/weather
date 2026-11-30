"""User-facing provenance. Building a credits page never requests upstream data."""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import Literal
from urllib.parse import urlencode

from .contract import Source
from .models import Place
from .sources import dwd, eccc, gismeteo, metno, nws, openmeteo, yandex_html

Lang = Literal["ru", "en"]
Text = tuple[str, str]
Link = tuple[Text, str]

CC_BY = (("Лицензия CC BY 4.0", "CC BY 4.0 licence"), "https://creativecommons.org/licenses/by/4.0/")
METEOFOR = "https://meteofor.lv/ru"
GISMETEO = "https://www.gismeteo.ru"
CREDIT_SITES = {
    "openmeteo": "https://open-meteo.com/",
    "geonames": "https://www.geonames.org/",
}


@dataclass(frozen=True)
class Credit:
    name: Text
    product: Link
    use: Text
    rights: Text
    rules: tuple[Link, ...]
    needs_permission: bool = False


CREDITS: dict[Source, Credit] = {
    "yandex": Credit(
        ("Яндекс Погода", "Yandex Weather"),
        (("Сайт Яндекс Погоды", "Yandex Weather website"), "https://yandex.ru/pogoda/"),
        ("Weather извлекает показания и прогноз из публичных страниц. Время, единицы и значки приведены к формату Weather.",
         "Weather extracts readings and forecasts from public pages and adapts times, units and icons to its display."),
        ("Разрешение на публикацию в Weather не подтверждено. Пункты 4.1–4.2 условий сайта описывают ограничения на повторное использование материалов и требование письменного разрешения.",
         "Permission to republish in Weather is unconfirmed. Sections 4.1–4.2 of the website terms describe reuse restrictions and when written permission is required."),
        ((("Условия сайта", "Website terms"), "https://yandex.ru/legal/weather_termsofuse/ru/"),),
        needs_permission=True,
    ),
    "gismeteo": Credit(
        ("Gismeteo / Meteofor", "Gismeteo / Meteofor"),
        (("Сайт Gismeteo", "Gismeteo website"), GISMETEO + "/"),
        ("Weather извлекает прогноз из публичных страниц Gismeteo или Meteofor. Приложение приводит часы, единицы и описания погоды к своему формату.",
         "Weather extracts forecasts from public pages on Gismeteo or Meteofor and adapts hours, units and weather descriptions to its display."),
        ("Разрешение на публикацию в Weather не подтверждено для обоих сайтов. Meteofor указывает, что данные прогноза предназначены для частного некоммерческого использования. Открытая лицензия Gismeteo на повторную публикацию прогнозов не найдена.",
         "Permission to republish in Weather is unconfirmed for both websites. Meteofor marks forecast data for private non-commercial use. No open licence for republishing Gismeteo forecasts was found."),
        ((("Соглашение Gismeteo", "Gismeteo agreement"), GISMETEO + "/page/agreement/"),
         (("Уведомление Meteofor под прогнозом", "Meteofor notice below the forecast"),
          METEOFOR + "/weather-riga-4136/month/")),
        needs_permission=True,
    ),
    "openmeteo": Credit(
        ("Open-Meteo", "Open-Meteo"),
        (("Weather Forecast API", "Weather Forecast API"), "https://open-meteo.com/en/docs"),
        ("Weather получает прогноз через API, переводит погодные коды в свои значки и подписи и форматирует время и единицы. Поиск населённых пунктов использует Open-Meteo Geocoding на основе GeoNames.",
         "Weather obtains forecasts through the API, maps weather codes to its own icons and labels, and formats times and units. Place search uses Open-Meteo Geocoding, based on GeoNames."),
        ("Данные прогноза доступны по CC BY 4.0 с указанием источника и изменений. У бесплатного сервиса API отдельные условия доступа, включая некоммерческое использование и лимиты запросов.",
         "Forecast data is available under CC BY 4.0 with credit and a notice of changes. The free API service has separate access terms, including non-commercial use and request limits."),
        ((("Атрибуция Open-Meteo", "Open-Meteo attribution"), "https://open-meteo.com/en/licence"),
         CC_BY,
         (("Условия сервиса API", "API service terms"), "https://open-meteo.com/en/terms"),
         (("Атрибуция геопоиска", "Geocoding attribution"), "https://open-meteo.com/en/docs/geocoding-api#attribution")),
    ),
    "nws": Credit(
        ("NOAA / National Weather Service", "NOAA / National Weather Service"),
        (("NWS Weather API", "NWS Weather API"), "https://www.weather.gov/documentation/services-web-api"),
        ("Weather использует почасовой прогноз NWS для ячейки, в которую входит выбранная точка. Приложение переводит единицы, собирает дневные диапазоны по местному времени и показывает прогноз на текущий час как оценку условий.",
         "Weather uses the NWS hourly forecast for the grid cell containing the selected point. It converts units, groups hours into local daily ranges, and uses the forecast for the current hour as an estimate of conditions."),
        ("Материалы NWS, созданные ведомством, находятся в общественном достоянии США, если не указано иное. NWS оговаривает, как представлять адаптированные материалы. Запросы Weather обозначены именем клиента. Для API действуют ограничения частоты запросов.",
         "NWS-produced material is in the U.S. public domain unless otherwise indicated. NWS sets conditions for presenting adapted material. Weather identifies the client in its requests. The API applies request rate limits."),
        ((("Правила использования материалов NWS", "NWS terms for use of its information"),
          "https://www.weather.gov/disclaimer"),),
    ),
    "eccc": Credit(
        ("Environment and Climate Change Canada", "Environment and Climate Change Canada"),
        (("City Page Weather", "City Page Weather"),
         "https://eccc-msc.github.io/open-data/msc-data/citypage-weather/readme_citypageweather_en/"),
        ("Weather использует наблюдения и прогноз City Page Weather для ближайшей подключённой зоны прогноза. Показания приведены к единицам, местному времени и погодным значкам приложения.",
         "Weather uses City Page Weather observations and forecasts for the nearest covered forecast area and adapts the readings to its units, local times, and weather icons."),
        ("Лицензия ECCC Data Services разрешает повторное использование с указанием источника. К предупреждениям и материалам третьих сторон применяются отдельные условия.",
         "The ECCC Data Services licence allows reuse with attribution. Additional conditions apply to alerts and third-party material."),
        ((("Лицензия ECCC Data Services", "ECCC Data Services licence"),
          "https://eccc-msc.github.io/open-data/licence/readme_en/"),
         (("Условия доступа MSC Open Data", "MSC Open Data service usage policy"),
          "https://eccc-msc.github.io/open-data/usage-policy/readme_en/")),
    ),
    "dwd": Credit(
        ("Deutscher Wetterdienst · MOSMIX", "Deutscher Wetterdienst · MOSMIX"),
        (("Каталог прогнозов MOSMIX", "MOSMIX forecast catalogue"), dwd.ROOT),
        ("Weather использует модельный прогноз MOSMIX для указанной станции. Дневные диапазоны рассчитаны из почасовых данных за местные даты. Значение «сейчас» берётся из прогноза.",
         "Weather uses the MOSMIX model forecast for the named station. Daily ranges are calculated from hourly data for local dates. The current reading is a forecast value."),
        ("Данные DWD Open Data доступны по CC BY 4.0 с указанием Deutscher Wetterdienst и изменений.",
         "DWD Open Data is available under CC BY 4.0 with credit to Deutscher Wetterdienst and a notice of changes."),
        ((("Указания DWD по атрибуции", "DWD attribution guidance"), "https://www.dwd.de/copyright"),
         CC_BY),
    ),
    "metno": Credit(
        ("MET Norway", "MET Norway"),
        (("Как читать Locationforecast", "How to read Locationforecast"),
         "https://docs.api.met.no/doc/locationforecast/HowTO"),
        ("Weather получает модельный прогноз Locationforecast для округлённых координат. Значение «сейчас» берётся из прогноза. На дальнем горизонте дневной диапазон рассчитан из доступных отсчётов, часть которых опубликована с шагом в шесть часов.",
         "Weather obtains the Locationforecast model forecast for rounded coordinates. The current reading is a forecast value. Further out, daily ranges use the available samples, some of which are six hours apart."),
        ("MET Norway публикует данные по CC BY 4.0 и NLOD 2.0. Weather указывает источник и изменения по CC BY 4.0. Weather указывает имя клиента, переиспользует ответы до истечения срока, проверяет обновления условными запросами и выдерживает паузу при ответе 429.",
         "MET Norway publishes data under CC BY 4.0 and NLOD 2.0. Weather credits the provider and describes changes under CC BY 4.0. Weather identifies the client, reuses unexpired responses, revalidates them with conditional requests and backs off on a 429 response."),
        (CC_BY,
         (("Лицензии MET Norway", "MET Norway licences"), "https://docs.api.met.no/doc/License.html"),
         (("Условия API", "API terms"), "https://docs.api.met.no/doc/TermsOfService")),
    ),
}

ORIGINAL = ("Прогноз для этой точки", "Forecast for this point")
RECORD = ("Исходные данные для этой точки (JSON)", "Source data for this point (JSON)")


def point_links(provider: Source, place: Place) -> tuple[Link, ...]:
    if provider == "yandex":
        return ((ORIGINAL, yandex_html.urls_for(place, "https://yandex.ru")[0]),)
    if provider == "gismeteo":
        links = []
        for name, host in (("Gismeteo", GISMETEO), ("Meteofor", METEOFOR)):
            urls = gismeteo.urls_for(place, host)
            if urls:
                links.append(((f"Прогноз {name} для этого города", f"{name} forecast for this city"), urls[0]))
        return tuple(links)
    if provider == "openmeteo":
        return ((RECORD, "https://api.open-meteo.com/v1/forecast?" + urlencode(openmeteo.forecast_params(place))),)
    if provider == "nws" and nws.covers(place):
        query = urlencode({"lat": f"{place.lat:.4f}", "lon": f"{place.lon:.4f}"})
        return ((ORIGINAL, "https://forecast.weather.gov/MapClick.php?" + query),)
    if provider == "eccc" and (site := eccc.site_for(place)):
        return ((RECORD, eccc.ITEMS + site[0] + "?f=json"),)
    if provider == "dwd" and (station := dwd.station_for(place)):
        return ((("Файл прогноза станции (KMZ)", "Station forecast file (KMZ)"), dwd.forecast_url(station.code)),)
    if provider == "metno" and metno.covers(place):
        return ((("Модель и разрешение для региона", "Model and resolution for the region"),
                 "https://docs.api.met.no/doc/locationforecast/datamodel"),)
    return ()


def render_credits(base: str, lang: Lang, provider: Source | None, place: Place | None) -> str:
    def local(text: Text) -> str:
        return escape(text[lang == "en"])

    def link(text: Text, url: str, *, external: bool = True) -> str:
        rel = ' rel="noreferrer"' if external else ''
        return f'<a href="{escape(url)}"{rel}>{local(text)}</a>'

    query = urlencode({"lang": lang})
    index_url = f"{base}/credits?{query}"
    app_link = link(("← Прогноз Weather", "← Weather forecast"), f"{base}/?{query}", external=False)
    index_title = ("Источники прогноза", "Forecast sources")
    independent = local((
        "Weather — независимый клиент. Прогнозы публикуют погодные службы.",
        "Weather is an independent client. Weather services publish the forecasts.",
    ))
    intro = local((
        "На каждой странице описано, как Weather показывает прогноз, и даны ссылки на оригинал и условия использования.",
        "Each page describes how Weather displays the forecast and links to the original product and its terms of use.",
    ))
    pending = local(("Разрешение не подтверждено", "Permission unconfirmed"))

    if provider is None:
        title = local(index_title)
        rows = []
        for key, credit in CREDITS.items():
            item = link(credit.name, f"{base}/credits/{key}?{query}", external=False)
            status = f'<small>{pending}</small>' if credit.needs_permission else ""
            rows.append(f"<li>{item}{status}</li>")
        content = f"<p>{independent} {intro}</p><ul>{''.join(rows)}</ul>"
    else:
        credit = CREDITS[provider]
        title = local(credit.name)
        app_link += link(index_title, index_url, external=False)
        content = f"<p>{local(credit.use)}</p>"
        if place and (originals := point_links(provider, place)):
            if not place.ad_hoc:
                name = (place.name_en or place.name) if lang == "en" else place.name
                content += f"<p>{escape(name)}</p>"
            content += "<ul>" + "".join(f"<li>{link(*item)}</li>" for item in originals) + "</ul>"
        content += f"<p>{link(*credit.product)}</p>"
        heading = local(("Условия использования", "Terms of use"))
        rules = "".join(f"<li>{link(*item)}</li>" for item in credit.rules)
        content += f"<h2>{heading}</h2><p>{local(credit.rights)}</p><ul>{rules}</ul>"
        content += f"<p>{independent}</p>"

    reviewed = local(("Условия проверены 30 ноября 2026 г.", "Terms reviewed on 30 November 2026."))
    return f"""<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · Weather</title>
<style>
  :root{{color-scheme:light dark;--bg:#f7f2e9;--fg:#202a35;--dim:#545d6a;--link:#4c5e83;--line:#d9d4d1}}
  @media(prefers-color-scheme:dark){{
    :root{{--bg:#202633;--fg:#faf2e4;--dim:#c3cbdf;--link:#c0ccec;--line:#46516a}}
  }}
  body{{margin:0;background:var(--bg);color:var(--fg);font:16px/1.6 system-ui,sans-serif}}
  main{{max-width:40rem;margin:auto;padding:28px 22px 48px}}
  nav{{display:flex;flex-wrap:wrap;gap:8px 24px}}
  h1{{margin:28px 0 14px;font-size:clamp(1.7rem,6vw,2.5rem);line-height:1.15;letter-spacing:-.025em}}
  h2{{margin:26px 0 0;font-size:1.15rem}}
  p{{margin:12px 0}}
  ul{{list-style:none;padding:0;margin:12px 0 22px}}
  li{{border-bottom:1px solid var(--line);padding:8px 0}}
  small{{display:block;color:var(--dim)}}
  a{{color:var(--link);text-underline-offset:.18em}}
  a:focus-visible{{outline:2px solid;outline-offset:3px}}
</style>
</head>
<body><main>
<nav>{app_link}</nav>
<h1>{title}</h1>
{content}
<small><time datetime="2026-11-30">{reviewed}</time></small>
</main></body></html>"""
