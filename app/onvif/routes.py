from datetime import datetime, timezone
from html import escape
from typing import Any

from fastapi import APIRouter, Request, Response
from defusedxml import ElementTree

from app.settings import get_settings
from app.store.repository import JsonConfigRepository
from app.onvif.soap import envelope, fault, parse_soap, validate_ws_password


router = APIRouter(prefix="/onvif")
MAX_SOAP_BYTES = 2 * 1024 * 1024


def base_url(request: Request) -> str:
    settings = get_settings()
    override = settings.advertised_host
    host = override or request.headers.get("host") or "127.0.0.1"
    if "://" not in host:
        host = f"{request.url.scheme}://{host}"
    return host.rstrip("/") + "/onvif"


async def authenticate(
    request: Request,
    repository: JsonConfigRepository,
) -> tuple[Any | None, str | None, Any | None]:
    raw = await request.body()
    if len(raw) > MAX_SOAP_BYTES:
        return None, "SOAP body exceeds 2 MiB", None
    soap, parse_error = parse_soap(raw)
    if parse_error:
        return None, parse_error, None
    if soap is None:
        return None, "invalid SOAP request", None
    if soap.operation == "GetSystemDateAndTime":
        return {}, None, soap
    if not soap.username:
        return None, "NotAuthorized: missing WS-Security Username", None
    camera = await repository.get_camera_for_internal_use(soap.username)
    if camera is None:
        return None, "NotAuthorized: unknown ONVIF user", None
    configured = camera.get("onvif_pass", "")
    if not validate_ws_password(soap, configured):
        return None, "NotAuthorized: invalid password", None
    camera["_virtual_username"] = soap.username
    return camera, None, soap


def soap_response(
    body: str,
    *,
    prefix: str,
    uri: str,
    soap: Any,
    status: int = 200,
) -> Response:
    xml, code, media_type = envelope(
        body,
        namespace_prefix=prefix,
        namespace_uri=uri,
        status=status,
        message_id=soap.message_id,
        response_action=f"{uri}/{soap.operation}Response",
    )
    return Response(content=xml, status_code=code, media_type=media_type)


def fault_response(reason: str) -> Response:
    xml, code, media_type = fault(reason)
    return Response(content=xml, status_code=code, media_type=media_type)


def soap_values(raw: bytes) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        root = ElementTree.fromstring(raw)
    except Exception:
        return values
    for element in root.iter():
        name = element.tag.rsplit("}", 1)[-1]
        if name in {"PresetToken", "PanTilt", "Zoom", "Timeout"} and element.text:
            values[name] = element.text.strip()
        if name in {"PanTilt", "Zoom"}:
            x = element.attrib.get("x")
            y = element.attrib.get("y")
            if x is not None:
                values[f"{name}_x"] = x
            if y is not None:
                values[f"{name}_y"] = y
    return values


def parse_timeout_seconds(value: str | None) -> float:
    if not value:
        return 5.0
    value = value.strip().upper()
    if value.startswith("PT") and value.endswith("S"):
        try:
            return max(0.1, min(30.0, float(value[2:-1])))
        except ValueError:
            pass
    return 5.0


@router.api_route("/device_service", methods=["GET", "POST"])
async def device_service(request: Request) -> Response:
    from app.main import app

    repository: JsonConfigRepository = app.state.config_repository
    camera, error, soap = await authenticate(request, repository)
    if error:
        return fault_response(error)
    assert soap is not None
    base = base_url(request)
    if soap.operation == "GetCapabilities":
        body = f'''<tds:GetCapabilitiesResponse><tds:Capabilities>
<tt:Device><tt:XAddr>{escape(base + "/device_service")}</tt:XAddr></tt:Device>
<tt:Media><tt:XAddr>{escape(base + "/media_service")}</tt:XAddr>
<tt:StreamingCapabilities><tt:RTPMulticast>false</tt:RTPMulticast><tt:RTP_TCP>true</tt:RTP_TCP><tt:RTP_RTSP_TCP>true</tt:RTP_RTSP_TCP></tt:StreamingCapabilities></tt:Media>
<tt:PTZ><tt:XAddr>{escape(base + "/ptz_service")}</tt:XAddr></tt:PTZ>
</tds:Capabilities></tds:GetCapabilitiesResponse>'''
    elif soap.operation == "GetServices":
        body = f'''<tds:GetServicesResponse>
<tds:Service><tds:Namespace>http://www.onvif.org/ver10/device/wsdl</tds:Namespace><tds:XAddr>{escape(base + "/device_service")}</tds:XAddr><tds:Version><tt:Major>2</tt:Major><tt:Minor>6</tt:Minor></tds:Version></tds:Service>
<tds:Service><tds:Namespace>http://www.onvif.org/ver10/media/wsdl</tds:Namespace><tds:XAddr>{escape(base + "/media_service")}</tds:XAddr><tds:Version><tt:Major>2</tt:Major><tt:Minor>6</tt:Minor></tds:Version></tds:Service>
<tds:Service><tds:Namespace>http://www.onvif.org/ver20/ptz/wsdl</tds:Namespace><tds:XAddr>{escape(base + "/ptz_service")}</tds:XAddr><tds:Version><tt:Major>2</tt:Major><tt:Minor>6</tt:Minor></tds:Version></tds:Service>
</tds:GetServicesResponse>'''
    elif soap.operation == "GetDeviceInformation":
        body = "<tds:GetDeviceInformationResponse><tds:Manufacturer>IRBridge</tds:Manufacturer><tds:Model>Hikvision-ISAPI-Bridge</tds:Model><tds:FirmwareVersion>1.0</tds:FirmwareVersion><tds:SerialNumber>IRBRIDGE-001</tds:SerialNumber><tds:HardwareId>STAGE2</tds:HardwareId></tds:GetDeviceInformationResponse>"
    elif soap.operation == "GetSystemDateAndTime":
        now = datetime.now(timezone.utc)
        body = f'''<tds:GetSystemDateAndTimeResponse><tds:SystemDateAndTime>
<tt:DateTimeType>NTP</tt:DateTimeType><tt:DaylightSavings>false</tt:DaylightSavings><tt:TimeZone><tt:TZ>UTC0</tt:TZ></tt:TimeZone>
<tt:UTCDateTime><tt:Time><tt:Hour>{now.hour}</tt:Hour><tt:Minute>{now.minute}</tt:Minute><tt:Second>{now.second}</tt:Second></tt:Time><tt:Date><tt:Year>{now.year}</tt:Year><tt:Month>{now.month}</tt:Month><tt:Day>{now.day}</tt:Day></tt:Date></tt:UTCDateTime>
</tds:SystemDateAndTime></tds:GetSystemDateAndTimeResponse>'''
    else:
        body = f"<tds:{escape(soap.operation)}Response />"
    return soap_response(body, prefix="tds", uri="http://www.onvif.org/ver10/device/wsdl", soap=soap)


@router.api_route("/media_service", methods=["GET", "POST"])
async def media_service(request: Request) -> Response:
    from app.main import app

    repository: JsonConfigRepository = app.state.config_repository
    camera, error, soap = await authenticate(request, repository)
    if error:
        return fault_response(error)
    assert camera is not None
    assert soap is not None
    if soap.operation == "GetVideoSources":
        body = '<trt:GetVideoSourcesResponse><trt:VideoSources token="VideoSource_1"><tt:Framerate>20</tt:Framerate><tt:Resolution><tt:Width>1920</tt:Width><tt:Height>1080</tt:Height></tt:Resolution></trt:VideoSources></trt:GetVideoSourcesResponse>'
    elif soap.operation == "GetProfiles":
        body = f'''<trt:GetProfilesResponse><trt:Profiles token="Profile_1" fixed="true">
<tt:Name>MainStream</tt:Name>
<tt:VideoSourceConfiguration token="VSrc_1"><tt:Name>MainVideoSource</tt:Name><tt:UseCount>1</tt:UseCount><tt:SourceToken>VideoSource_1</tt:SourceToken><tt:Bounds x="0" y="0" width="1920" height="1080"/></tt:VideoSourceConfiguration>
<tt:PTZConfiguration token="PTZCfg_1"><tt:Name>IRPresetPTZ</tt:Name><tt:UseCount>1</tt:UseCount><tt:NodeToken>PTZNode_1</tt:NodeToken></tt:PTZConfiguration>
</trt:Profiles></trt:GetProfilesResponse>'''
    elif soap.operation == "GetStreamUri":
        uri = f"rtsp://{escape(str(camera['ip']))}:554/Streaming/Channels/101"
        body = f"<trt:GetStreamUriResponse><trt:MediaUri><tt:Uri>{uri}</tt:Uri><tt:InvalidAfterConnect>false</tt:InvalidAfterConnect><tt:InvalidAfterReboot>false</tt:InvalidAfterReboot><tt:Timeout>PT60S</tt:Timeout></trt:MediaUri></trt:GetStreamUriResponse>"
    else:
        body = f"<trt:{escape(soap.operation)}Response />"
    return soap_response(body, prefix="trt", uri="http://www.onvif.org/ver10/media/wsdl", soap=soap)


@router.api_route("/ptz_service", methods=["GET", "POST"])
async def ptz_service(request: Request) -> Response:
    from app.main import app

    repository: JsonConfigRepository = app.state.config_repository
    camera, error, soap = await authenticate(request, repository)
    if error:
        return fault_response(error)
    assert camera is not None
    assert soap is not None
    if soap.operation == "GetPresets":
        actions = await repository.list_actions()
        allowed = camera.get("actions")
        if allowed is not None:
            actions = {token: action for token, action in actions.items() if token in allowed}
        preset_xml = "".join(
            f"<tptz:Preset token=\"{escape(token)}\"><tt:Name>{escape(action['label'])}</tt:Name></tptz:Preset>"
            for token, action in actions.items()
        )
        body = f"<tptz:GetPresetsResponse>{preset_xml}</tptz:GetPresetsResponse>"
    elif soap.operation == "GetConfigurations":
        body = '<tptz:GetConfigurationsResponse><tptz:PTZConfiguration token="PTZCfg_1"><tt:Name>IRPresetPTZ</tt:Name><tt:UseCount>1</tt:UseCount><tt:NodeToken>PTZNode_1</tt:NodeToken></tptz:PTZConfiguration></tptz:GetConfigurationsResponse>'
    elif soap.operation == "GetNodes":
        body = '''<tptz:GetNodesResponse><tptz:PTZNode token="PTZNode_1" FixedHomePosition="true">
<tt:Name>IRPresetNode</tt:Name>
<tt:SupportedPTZSpaces>
<tt:AbsolutePanTiltPositionSpace><tt:URI>http://www.onvif.org/ver10/tptz/PanTiltSpaces/PositionGenericSpace</tt:URI><tt:XRange><tt:Min>-1</tt:Min><tt:Max>1</tt:Max></tt:XRange><tt:YRange><tt:Min>-1</tt:Min><tt:Max>1</tt:Max></tt:YRange></tt:AbsolutePanTiltPositionSpace>
<tt:RelativePanTiltTranslationSpace><tt:URI>http://www.onvif.org/ver10/tptz/PanTiltSpaces/TranslationGenericSpace</tt:URI><tt:XRange><tt:Min>-1</tt:Min><tt:Max>1</tt:Max></tt:XRange><tt:YRange><tt:Min>-1</tt:Min><tt:Max>1</tt:Max></tt:YRange></tt:RelativePanTiltTranslationSpace>
<tt:ContinuousPanTiltVelocitySpace><tt:URI>http://www.onvif.org/ver10/tptz/PanTiltSpaces/VelocityGenericSpace</tt:URI><tt:XRange><tt:Min>-1</tt:Min><tt:Max>1</tt:Max></tt:XRange><tt:YRange><tt:Min>-1</tt:Min><tt:Max>1</tt:Max></tt:YRange></tt:ContinuousPanTiltVelocitySpace>
<tt:AbsoluteZoomPositionSpace><tt:URI>http://www.onvif.org/ver10/tptz/ZoomSpaces/PositionGenericSpace</tt:URI><tt:XRange><tt:Min>0</tt:Min><tt:Max>1</tt:Max></tt:XRange></tt:AbsoluteZoomPositionSpace>
<tt:RelativeZoomTranslationSpace><tt:URI>http://www.onvif.org/ver10/tptz/ZoomSpaces/TranslationGenericSpace</tt:URI><tt:XRange><tt:Min>-1</tt:Min><tt:Max>1</tt:Max></tt:XRange></tt:RelativeZoomTranslationSpace>
<tt:ContinuousZoomVelocitySpace><tt:URI>http://www.onvif.org/ver10/tptz/ZoomSpaces/VelocityGenericSpace</tt:URI><tt:XRange><tt:Min>-1</tt:Min><tt:Max>1</tt:Max></tt:XRange></tt:ContinuousZoomVelocitySpace>
</tt:SupportedPTZSpaces>
<tt:MaximumNumberOfPresets>100</tt:MaximumNumberOfPresets>
</tptz:PTZNode></tptz:GetNodesResponse>'''
    elif soap.operation == "GetStatus":
        body = '''<tptz:GetStatusResponse><tptz:PTZStatus>
<tt:Position><tt:PanTilt x="0" y="0"/><tt:Zoom x="0"/></tt:Position>
<tt:MoveStatus><tt:PanTilt>IDLE</tt:PanTilt><tt:Zoom>IDLE</tt:Zoom></tt:MoveStatus>
<tt:UtcTime>2026-12-13T00:00:00Z</tt:UtcTime>
</tptz:PTZStatus></tptz:GetStatusResponse>'''
    elif soap.operation == "GetConfigurationOptions":
        body = '''<tptz:GetConfigurationOptionsResponse><tptz:PTZConfigurationOptions>
<tt:Spaces>
<tt:ContinuousPanTiltVelocitySpace><tt:URI>http://www.onvif.org/ver10/tptz/PanTiltSpaces/VelocityGenericSpace</tt:URI><tt:XRange><tt:Min>-1</tt:Min><tt:Max>1</tt:Max></tt:XRange><tt:YRange><tt:Min>-1</tt:Min><tt:Max>1</tt:Max></tt:YRange></tt:ContinuousPanTiltVelocitySpace>
<tt:ContinuousZoomVelocitySpace><tt:URI>http://www.onvif.org/ver10/tptz/ZoomSpaces/VelocityGenericSpace</tt:URI><tt:XRange><tt:Min>-1</tt:Min><tt:Max>1</tt:Max></tt:XRange></tt:ContinuousZoomVelocitySpace>
</tt:Spaces>
</tptz:PTZConfigurationOptions></tptz:GetConfigurationOptionsResponse>'''
    elif soap.operation == "GetServiceCapabilities":
        body = '<tptz:GetServiceCapabilitiesResponse><tptz:Capabilities EFlip="false" Reverse="false" GetCompatibleConfigurations="false"/></tptz:GetServiceCapabilitiesResponse>'
    elif soap.operation == "GotoPreset":
        raw = await request.body()
        values = soap_values(raw)
        token = values.get("PresetToken", "")
        result = await app.state.isapi_engine.execute_action(
            camera["_virtual_username"],
            token,
        )
        if not result.ok:
            return fault_response(result.message)
        body = "<tptz:GotoPresetResponse />"
    elif soap.operation == "ContinuousMove":
        raw = await request.body()
        values = soap_values(raw)
        pan = float(values.get("PanTilt_x", "0") or "0")
        tilt = float(values.get("PanTilt_y", "0") or "0")
        zoom = float(values.get("Zoom_x", "0") or "0")
        pan = max(-1.0, min(1.0, pan))
        tilt = max(-1.0, min(1.0, tilt))
        zoom = max(-1.0, min(1.0, zoom))
        timeout = parse_timeout_seconds(values.get("Timeout"))
        result = await app.state.isapi_engine.continuous_move(
            camera["_virtual_username"],
            pan,
            tilt,
            zoom,
        )
        if not result.ok:
            return fault_response(result.message)
        app.state.auto_stop.replace(camera["_virtual_username"], timeout)
        body = "<tptz:ContinuousMoveResponse />"
    elif soap.operation == "Stop":
        app.state.auto_stop.cancel(camera["_virtual_username"])
        result = await app.state.isapi_engine.stop(camera["_virtual_username"])
        if not result.ok:
            return fault_response(result.message)
        body = "<tptz:StopResponse />"
    else:
        body = f"<tptz:{escape(soap.operation)}Response />"
    return soap_response(body, prefix="tptz", uri="http://www.onvif.org/ver20/ptz/wsdl", soap=soap)
