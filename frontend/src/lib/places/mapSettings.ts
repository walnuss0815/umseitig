import { api, type MapSettings } from '#lib/api/client.js';
import { m } from '#lib/paraglide/messages.js';

let loaded: Promise<MapSettings | null> | undefined;

// The map settings, asked once per page load; null (an error) means the map is off. The admin
// page calls `forgetMapSettings` after it saved.
export function loadMapSettings(): Promise<MapSettings | null> {
	loaded ??= api
		.GET('/settings/map')
		.then(({ data }) => data ?? null)
		.catch(() => null)
		.then((settings) => {
			if (!settings) loaded = undefined;
			return settings;
		});
	return loaded;
}

export const forgetMapSettings = () => {
	loaded = undefined;
};

// The texts of maplibre's controls, in the language of the app.
export const mapLocale = (): Record<string, string> => ({
	'AttributionControl.ToggleAttribution': m.map_locale_AttributionControl_ToggleAttribution(),
	'AttributionControl.MapFeedback': m.map_locale_AttributionControl_MapFeedback(),
	'FullscreenControl.Enter': m.map_locale_FullscreenControl_Enter(),
	'FullscreenControl.Exit': m.map_locale_FullscreenControl_Exit(),
	'GeolocateControl.FindMyLocation': m.map_locale_GeolocateControl_FindMyLocation(),
	'GeolocateControl.LocationNotAvailable': m.map_locale_GeolocateControl_LocationNotAvailable(),
	'LogoControl.Title': m.map_locale_LogoControl_Title(),
	'Map.Title': m.map_locale_Map_Title(),
	'Marker.Title': m.map_locale_Marker_Title(),
	'NavigationControl.ResetBearing': m.map_locale_NavigationControl_ResetBearing(),
	'NavigationControl.ZoomIn': m.map_locale_NavigationControl_ZoomIn(),
	'NavigationControl.ZoomOut': m.map_locale_NavigationControl_ZoomOut(),
	'Popup.Close': m.map_locale_Popup_Close(),
	'ScaleControl.Feet': m.map_locale_ScaleControl_Feet(),
	'ScaleControl.Meters': m.map_locale_ScaleControl_Meters(),
	'ScaleControl.Kilometers': m.map_locale_ScaleControl_Kilometers(),
	'ScaleControl.Miles': m.map_locale_ScaleControl_Miles(),
	'ScaleControl.NauticalMiles': m.map_locale_ScaleControl_NauticalMiles(),
	'GlobeControl.Enable': m.map_locale_GlobeControl_Enable(),
	'GlobeControl.Disable': m.map_locale_GlobeControl_Disable(),
	'TerrainControl.Enable': m.map_locale_TerrainControl_Enable(),
	'TerrainControl.Disable': m.map_locale_TerrainControl_Disable(),
	'CooperativeGesturesHandler.WindowsHelpText':
		m.map_locale_CooperativeGesturesHandler_WindowsHelpText(),
	'CooperativeGesturesHandler.MacHelpText': m.map_locale_CooperativeGesturesHandler_MacHelpText(),
	'CooperativeGesturesHandler.MobileHelpText':
		m.map_locale_CooperativeGesturesHandler_MobileHelpText()
});

// What the map picker hands back.
export type PickedPoint = { name: string; latitude: string; longitude: string };
