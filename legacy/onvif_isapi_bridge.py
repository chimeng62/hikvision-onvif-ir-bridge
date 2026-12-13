from flask import Flask, Response, request
import requests
from requests.auth import HTTPDigestAuth
import threading
import xml.etree.ElementTree as ET
import datetime
import os

app = Flask(__name__)

HOST_IP = os.getenv("BRIDGE_ADVERTISSED_HOST", "127.0.0.1")
PORT = int(os.getenv("PORT", "8000"))
CAMERA_IP = os.getenv("CAMERA_IP")
CAMERA_USER = os.getenv("CAMERA_USER", "")
CAMERA_PASS = os.getenv("CAMERA_PASS", "")
ISAPI_URL = f"http://{CAMERA_IP}/ISAPI/Image/channels/1/supplementLight" if CAMERA_IP else ""

PROFILE_TOKEN = "Profile_1"
PTZ_CONFIG_TOKEN = "PTZCfg_1"

ISAPI_LOCK = threading.Lock()
HTTP_SESSION = requests.Session()

XML_IR_ON = """<?xml version="1.0" encoding="UTF-8"?>
<SupplementLight xmlns="http://www.hikvision.com/ver20/XMLSchema" version="2.0">
    <supplementLightMode>irLight</supplementLightMode>
    <mixedLightBrightnessRegulatMode>auto</mixedLightBrightnessRegulatMode>
    <whiteLightBrightness>50</whiteLightBrightness>
    <irLightBrightness>100</irLightBrightness>
</SupplementLight>"""

XML_IR_OFF = """<?xml version="1.0" encoding="UTF-8"?>
<SupplementLight xmlns="http://www.hikvision.com/ver20/XMLSchema" version="2.0">
    <supplementLightMode>close</supplementLightMode>
    <mixedLightBrightnessRegulatMode>auto</mixedLightBrightnessRegulatMode>
    <whiteLightBrightness>50</whiteLightBrightness>
    <irLightBrightness>100</irLightBrightness>
</SupplementLight>"""


def set_ir_state(enable_ir: bool) -> tuple[bool, str]:
    payload = XML_IR_ON if enable_ir else XML_IR_OFF
    mode_label = "IR ON (irLight)" if enable_ir else "IR OFF (close)"
    with ISAPI_LOCK:
        try:
            resp = HTTP_SESSION.put(
                ISAPI_URL,
                data=payload.encode("utf-8"),
                headers={"Content-Type": "application/xml; charset=utf-8"},
                auth=HTTPDigestAuth(CAMERA_USER, CAMERA_PASS),
                timeout=5,
            )
            ok = 200 <= resp.status_code < 300
            return ok, f"{mode_label} -> HTTP {resp.status_code}"
        except requests.RequestException as exc:
            return False, f"{mode_label} -> Request error: {exc}"


def parse_soap_request(raw_xml: str) -> tuple[str, str | None]:
    op = "Unknown"
    msg_id = None
    try:
        root = ET.fromstring(raw_xml)
        for elem in root.iter():
            local = elem.tag.split("}")[-1]
            if local == "MessageID" and elem.text:
                msg_id = elem.text.strip()
            elif local == "Body":
                for child in elem:
                    op = child.tag.split("}")[-1]
                    break
    except ET.ParseError:
        pass
    return op, msg_id


def soap_response(xml_body: str, status: int = 200, relates_to: str | None = None, action_uri: str | None = None) -> Response:
    header_parts = []
    if relates_to:
        header_parts.append(
            f'<wsa:RelatesTo xmlns:wsa="http://www.w3.org/2005/08/addressing">{relates_to}</wsa:RelatesTo>'
        )
    if action_uri:
        header_parts.append(
            f'<wsa:Action xmlns:wsa="http://www.w3.org/2005/08/addressing">{action_uri}</wsa:Action>'
        )
    header_xml = f"<SOAP-ENV:Header>{''.join(header_parts)}</SOAP-ENV:Header>" if header_parts else ""

    envelope = f"""<?xml version="1.0" encoding="UTF-8"?>
<SOAP-ENV:Envelope xmlns:SOAP-ENV="http://www.w3.org/2003/05/soap-envelope"
                   xmlns:tds="http://www.onvif.org/ver10/device/wsdl"
                   xmlns:trt="http://www.onvif.org/ver10/media/wsdl"
                   xmlns:tptz="http://www.onvif.org/ver20/ptz/wsdl"
                   xmlns:tt="http://www.onvif.org/ver10/schema">
  {header_xml}
  <SOAP-ENV:Body>
    {xml_body}
  </SOAP-ENV:Body>
</SOAP-ENV:Envelope>"""
    return Response(envelope.strip(), status=status, mimetype="application/soap+xml; charset=utf-8")


@app.before_request
def log_incoming():
    ts = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]
    raw = request.get_data(as_text=True)
    op, _ = parse_soap_request(raw)
    if op != "GetSystemDateAndTime":
        print(f"[{ts}] {request.remote_addr} -> {request.method} {request.path} | Op: {op}")


@app.route("/onvif/device_service", methods=["GET", "POST"])
def device_service():
    raw = request.get_data(as_text=True)
    op, msg_id = parse_soap_request(raw)
    base_url = f"http://{HOST_IP}:{PORT}/onvif"
    resp_action = f"http://www.onvif.org/ver10/device/wsdl/{op}Response"

    if op == "GetCapabilities":
        body = f"""
        <tds:GetCapabilitiesResponse>
          <tds:Capabilities>
            <tt:Device>
              <tt:XAddr>{base_url}/device_service</tt:XAddr>
            </tt:Device>
            <tt:Media>
              <tt:XAddr>{base_url}/media_service</tt:XAddr>
              <tt:StreamingCapabilities>
                <tt:RTPMulticast>false</tt:RTPMulticast>
                <tt:RTP_TCP>true</tt:RTP_TCP>
                <tt:RTP_RTSP_TCP>true</tt:RTP_RTSP_TCP>
              </tt:StreamingCapabilities>
            </tt:Media>
            <tt:PTZ>
              <tt:XAddr>{base_url}/ptz_service</tt:XAddr>
            </tt:PTZ>
          </tds:Capabilities>
        </tds:GetCapabilitiesResponse>"""
        return soap_response(body, relates_to=msg_id, action_uri=resp_action)

    if op == "GetServices":
        body = f"""
        <tds:GetServicesResponse>
          <tds:Service>
            <tds:Namespace>http://www.onvif.org/ver10/device/wsdl</tds:Namespace>
            <tds:XAddr>{base_url}/device_service</tds:XAddr>
            <tds:Version><tt:Major>2</tt:Major><tt:Minor>6</tt:Minor></tds:Version>
          </tds:Service>
          <tds:Service>
            <tds:Namespace>http://www.onvif.org/ver10/media/wsdl</tds:Namespace>
            <tds:XAddr>{base_url}/media_service</tds:XAddr>
            <tds:Version><tt:Major>2</tt:Major><tt:Minor>6</tt:Minor></tds:Version>
          </tds:Service>
          <tds:Service>
            <tds:Namespace>http://www.onvif.org/ver20/ptz/wsdl</tds:Namespace>
            <tds:XAddr>{base_url}/ptz_service</tds:XAddr>
            <tds:Version><tt:Major>2</tt:Major><tt:Minor>6</tt:Minor></tds:Version>
          </tds:Service>
        </tds:GetServicesResponse>"""
        return soap_response(body, relates_to=msg_id, action_uri=resp_action)

    if op == "GetDeviceInformation":
        body = """
        <tds:GetDeviceInformationResponse>
          <tds:Manufacturer>IRBridge</tds:Manufacturer>
          <tds:Model>Hikvision-ISAPI-Bridge</tds:Model>
          <tds:FirmwareVersion>0.2-isapi</tds:FirmwareVersion>
          <tds:SerialNumber>IRBRIDGE-001</tds:SerialNumber>
          <tds:HardwareId>PHASE2</tds:HardwareId>
        </tds:GetDeviceInformationResponse>"""
        return soap_response(body, relates_to=msg_id, action_uri=resp_action)

    if op == "GetSystemDateAndTime":
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        now_local = datetime.datetime.now().astimezone()
        body = f"""
        <tds:GetSystemDateAndTimeResponse>
          <tds:SystemDateAndTime>
            <tt:DateTimeType>NTP</tt:DateTimeType>
            <tt:DaylightSavings>false</tt:DaylightSavings>
            <tt:TimeZone>
              <tt:TZ>UTC0</tt:TZ>
            </tt:TimeZone>
            <tt:UTCDateTime>
              <tt:Time>
                <tt:Hour>{now_utc.hour}</tt:Hour>
                <tt:Minute>{now_utc.minute}</tt:Minute>
                <tt:Second>{now_utc.second}</tt:Second>
              </tt:Time>
              <tt:Date>
                <tt:Year>{now_utc.year}</tt:Year>
                <tt:Month>{now_utc.month}</tt:Month>
                <tt:Day>{now_utc.day}</tt:Day>
              </tt:Date>
            </tt:UTCDateTime>
            <tt:LocalDateTime>
              <tt:Time>
                <tt:Hour>{now_local.hour}</tt:Hour>
                <tt:Minute>{now_local.minute}</tt:Minute>
                <tt:Second>{now_local.second}</tt:Second>
              </tt:Time>
              <tt:Date>
                <tt:Year>{now_local.year}</tt:Year>
                <tt:Month>{now_local.month}</tt:Month>
                <tt:Day>{now_local.day}</tt:Day>
              </tt:Date>
            </tt:LocalDateTime>
          </tds:SystemDateAndTime>
        </tds:GetSystemDateAndTimeResponse>"""
        return soap_response(body, relates_to=msg_id, action_uri=resp_action)

    body = f'<tds:{op}Response xmlns:tds="http://www.onvif.org/ver10/device/wsdl" />'
    return soap_response(body, relates_to=msg_id, action_uri=resp_action)


@app.route("/onvif/media_service", methods=["GET", "POST"])
def media_service():
    raw = request.get_data(as_text=True)
    op, msg_id = parse_soap_request(raw)
    resp_action = f"http://www.onvif.org/ver10/media/wsdl/{op}Response"

    if op == "GetVideoSources":
        body = """
        <trt:GetVideoSourcesResponse>
          <trt:VideoSources token="VideoSource_1">
            <tt:Framerate>20</tt:Framerate>
            <tt:Resolution>
              <tt:Width>1920</tt:Width>
              <tt:Height>1080</tt:Height>
            </tt:Resolution>
          </trt:VideoSources>
        </trt:GetVideoSourcesResponse>"""
        return soap_response(body, relates_to=msg_id, action_uri=resp_action)

    if op == "GetProfiles":
        body = f"""
        <trt:GetProfilesResponse>
          <trt:Profiles token="{PROFILE_TOKEN}" fixed="true">
            <tt:Name>MainStream</tt:Name>
            <tt:VideoSourceConfiguration token="VSrc_1">
              <tt:Name>MainVideoSource</tt:Name>
              <tt:UseCount>1</tt:UseCount>
              <tt:SourceToken>VideoSource_1</tt:SourceToken>
              <tt:Bounds x="0" y="0" width="1920" height="1080" />
            </tt:VideoSourceConfiguration>
            <tt:VideoEncoderConfiguration token="VEnc_1">
              <tt:Name>MainVideo</tt:Name>
              <tt:UseCount>1</tt:UseCount>
              <tt:Encoding>H264</tt:Encoding>
              <tt:Resolution>
                <tt:Width>1920</tt:Width>
                <tt:Height>1080</tt:Height>
              </tt:Resolution>
              <tt:RateControl>
                <tt:FrameRateLimit>20</tt:FrameRateLimit>
                <tt:EncodingInterval>1</tt:EncodingInterval>
                <tt:BitrateLimit>4096</tt:BitrateLimit>
              </tt:RateControl>
            </tt:VideoEncoderConfiguration>
            <tt:PTZConfiguration token="{PTZ_CONFIG_TOKEN}">
              <tt:Name>IRPresetPTZ</tt:Name>
              <tt:UseCount>1</tt:UseCount>
              <tt:NodeToken>PTZNode_1</tt:NodeToken>
              <tt:DefaultAbsolutePantTiltPositionSpace>http://www.onvif.org/ver10/tptz/PanTiltSpaces/PositionGenericSpace</tt:DefaultAbsolutePantTiltPositionSpace>
              <tt:DefaultAbsoluteZoomPositionSpace>http://www.onvif.org/ver10/tptz/ZoomSpaces/PositionGenericSpace</tt:DefaultAbsoluteZoomPositionSpace>
              <tt:DefaultRelativePanTiltTranslationSpace>http://www.onvif.org/ver10/tptz/PanTiltSpaces/TranslationGenericSpace</tt:DefaultRelativePanTiltTranslationSpace>
              <tt:DefaultRelativeZoomTranslationSpace>http://www.onvif.org/ver10/tptz/ZoomSpaces/TranslationGenericSpace</tt:DefaultRelativeZoomTranslationSpace>
              <tt:DefaultContinuousPanTiltVelocitySpace>http://www.onvif.org/ver10/tptz/PanTiltSpaces/VelocityGenericSpace</tt:DefaultContinuousPanTiltVelocitySpace>
              <tt:DefaultContinuousZoomVelocitySpace>http://www.onvif.org/ver10/tptz/ZoomSpaces/VelocityGenericSpace</tt:DefaultContinuousZoomVelocitySpace>
              <tt:DefaultPTZSpeed>
                <tt:PanTilt x="0.5" y="0.5" space="http://www.onvif.org/ver10/tptz/PanTiltSpaces/GenericSpeedSpace" />
                <tt:Zoom x="0.5" space="http://www.onvif.org/ver10/tptz/ZoomSpaces/GenericSpeedSpace" />
              </tt:DefaultPTZSpeed>
              <tt:DefaultPTZTimeout>PT5S</tt:DefaultPTZTimeout>
            </tt:PTZConfiguration>
          </trt:Profiles>
        </trt:GetProfilesResponse>"""
        return soap_response(body, relates_to=msg_id, action_uri=resp_action)

    if op == "GetStreamUri":
        body = f"""
        <trt:GetStreamUriResponse>
          <trt:MediaUri>
            <tt:Uri>rtsp://{CAMERA_IP}:554/Streaming/Channels/101</tt:Uri>
            <tt:InvalidAfterConnect>false</tt:InvalidAfterConnect>
            <tt:InvalidAfterReboot>false</tt:InvalidAfterReboot>
            <tt:Timeout>PT60S</tt:Timeout>
          </trt:MediaUri>
        </trt:GetStreamUriResponse>"""
        return soap_response(body, relates_to=msg_id, action_uri=resp_action)

    body = f'<trt:{op}Response xmlns:trt="http://www.onvif.org/ver10/media/wsdl" />'
    return soap_response(body, relates_to=msg_id, action_uri=resp_action)


@app.route("/onvif/ptz_service", methods=["GET", "POST"])
def ptz_service():
    raw = request.get_data(as_text=True)
    op, msg_id = parse_soap_request(raw)
    resp_action = f"http://www.onvif.org/ver20/ptz/wsdl/{op}Response"

    if op == "GetPresets":
        body = """
        <tptz:GetPresetsResponse>
          <tptz:Preset token="98">
            <tt:Name>IR ON</tt:Name>
          </tptz:Preset>
          <tptz:Preset token="99">
            <tt:Name>IR OFF</tt:Name>
          </tptz:Preset>
        </tptz:GetPresetsResponse>"""
        return soap_response(body, relates_to=msg_id, action_uri=resp_action)

    if op == "GetConfigurations":
        body = f"""
        <tptz:GetConfigurationsResponse>
          <tptz:PTZConfiguration token="{PTZ_CONFIG_TOKEN}">
            <tt:Name>IRPresetPTZ</tt:Name>
            <tt:UseCount>1</tt:UseCount>
            <tt:NodeToken>PTZNode_1</tt:NodeToken>
          </tptz:PTZConfiguration>
        </tptz:GetConfigurationsResponse>"""
        return soap_response(body, relates_to=msg_id, action_uri=resp_action)

    if op == "GetNodes":
        body = """
        <tptz:GetNodesResponse>
          <tptz:PTZNode token="PTZNode_1" FixedHomePosition="true">
            <tt:Name>IRPresetNode</tt:Name>
            <tt:SupportedPTZSpaces />
            <tt:MaximumNumberOfPresets>100</tt:MaximumNumberOfPresets>
          </tptz:PTZNode>
        </tptz:GetNodesResponse>"""
        return soap_response(body, relates_to=msg_id, action_uri=resp_action)

    if op == "GotoPreset":
        token = ""
        try:
            root = ET.fromstring(raw)
            for elem in root.iter():
                if elem.tag.split("}")[-1] == "PresetToken" and elem.text:
                    token = elem.text.strip()
        except ET.ParseError:
            pass

        if token == "98":
            ok, status_msg = set_ir_state(True)
            print(f"*** GotoPreset token='98' -> {status_msg} ***")
        elif token == "99":
            ok, status_msg = set_ir_state(False)
            print(f"*** GotoPreset token='99' -> {status_msg} ***")
        else:
            print(f"*** GotoPreset ignored unknown token='{token}' ***")

        body = "<tptz:GotoPresetResponse />"
        return soap_response(body, relates_to=msg_id, action_uri=resp_action)

    body = f'<tptz:{op}Response xmlns:tptz="http://www.onvif.org/ver20/ptz/wsdl" />'
    return soap_response(body, relates_to=msg_id, action_uri=resp_action)


if __name__ == "__main__":
    if not CAMERA_IP or not CAMERA_USER or not CAMERA_PASS:
        raise SystemExit("Set CAMERA_IP, CAMERA_USER, and CAMERA_PASS environment variables")
    print(f"Target Hikvision ISAPI endpoint: {ISAPI_URL}")
    print(f"ONVIF-to-ISAPI Bridge listening on http://{HOST_IP}:{PORT}/onvif/device_service")
    app.run(host="0.0.0.0", port=PORT, debug=False)