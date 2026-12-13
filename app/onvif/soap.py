import base64
import hashlib
import hmac
from dataclasses import dataclass
from html import escape
from xml.etree.ElementTree import Element

from defusedxml import ElementTree
from fastapi import Request


@dataclass(frozen=True)
class SoapRequest:
    operation: str
    message_id: str | None
    username: str | None
    password: str | None
    password_type: str | None
    nonce: str | None
    created: str | None


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].split(":")[-1]


def parse_soap(raw: bytes) -> tuple[SoapRequest | None, str | None]:
    if not raw:
        return None, "empty SOAP body"
    try:
        root = ElementTree.fromstring(raw)
    except Exception as exc:
        return None, f"malformed SOAP XML: {exc}"

    operation = "Unknown"
    message_id: str | None = None
    username: str | None = None
    password: str | None = None
    password_type: str | None = None
    nonce: str | None = None
    created: str | None = None

    body = None
    for element in root.iter():
        name = local_name(element.tag)
        if name == "MessageID" and element.text:
            message_id = element.text.strip()
        elif name == "Body":
            body = element
        elif name == "Username" and element.text:
            username = element.text.strip()
        elif name == "Password" and element.text:
            password = element.text.strip()
            password_type = element.attrib.get("Type")
        elif name == "Nonce" and element.text:
            nonce = element.text.strip()
        elif name == "Created" and element.text:
            created = element.text.strip()

    if body is not None:
        for child in list(body):
            operation = local_name(child.tag)
            break

    return SoapRequest(
        operation=operation,
        message_id=message_id,
        username=username,
        password=password,
        password_type=password_type,
        nonce=nonce,
        created=created,
    ), None


def validate_ws_password(
    soap: SoapRequest,
    configured_password: str,
) -> bool:
    # An empty virtual password deliberately enables username-only routing.
    # The username is still checked against the JSON camera key.
    if not configured_password:
        return soap.username is not None
    if soap.password is None:
        return False

    password_type = soap.password_type or ""
    if "PasswordText" in password_type or (
        password_type == "" and soap.nonce is None
    ):
        return hmac.compare_digest(soap.password, configured_password)
    if soap.nonce is None or soap.created is None:
        return False
    try:
        nonce_bytes = base64.b64decode(soap.nonce, validate=True)
    except Exception:
        return False
    digest = base64.b64encode(
        hashlib.sha1(nonce_bytes + soap.created.encode("utf-8") + configured_password.encode("utf-8")).digest()
    ).decode("ascii")
    return hmac.compare_digest(digest, soap.password)


def envelope(
    body: str,
    *,
    namespace_prefix: str,
    namespace_uri: str,
    status: int = 200,
    message_id: str | None = None,
    response_action: str | None = None,
) -> tuple[str, int, str]:
    header = ""
    if message_id or response_action:
        relates = (
            f'<wsa:RelatesTo Relationship="http://www.w3.org/2005/08/addressing/reply">{message_id}</wsa:RelatesTo>'
            if message_id
            else ""
        )
        action = (
            f"<wsa:Action>{response_action}</wsa:Action>"
            if response_action
            else ""
        )
        header = (
            '<SOAP-ENV:Header xmlns:wsa="http://www.w3.org/2005/08/addressing">'
            f"{relates}{action}</wsa:Header>"
        ).replace("</wsa:Header>", "</SOAP-ENV:Header>")
    xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<SOAP-ENV:Envelope
 xmlns:SOAP-ENV="http://www.w3.org/2003/05/soap-envelope"
 xmlns:{namespace_prefix}="{namespace_uri}"
 xmlns:tt="http://www.onvif.org/ver10/schema">
 {header}
 <SOAP-ENV:Body>{body}</SOAP-ENV:Body>
</SOAP-ENV:Envelope>'''
    return xml, status, "application/soap+xml; charset=utf-8"


def fault(reason: str, subcode: str = "NotAuthorized") -> tuple[str, int, str]:
    reason = escape(reason)
    xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<SOAP-ENV:Envelope xmlns:SOAP-ENV="http://www.w3.org/2003/05/soap-envelope">
 <SOAP-ENV:Body>
  <SOAP-ENV:Fault>
   <SOAP-ENV:Code>
    <SOAP-ENV:Value>SOAP-ENV:Sender</SOAP-ENV:Value>
    <SOAP-ENV:Subcode><SOAP-ENV:Value>SOAP-ENV:{subcode}</SOAP-ENV:Value></SOAP-ENV:Subcode>
   </SOAP-ENV:Code>
   <SOAP-ENV:Reason><SOAP-ENV:Text xml:lang="en">{reason}</SOAP-ENV:Text></SOAP-ENV:Reason>
  </SOAP-ENV:Fault>
 </SOAP-ENV:Body>
</SOAP-ENV:Envelope>'''
    return xml, 500, "application/soap+xml; charset=utf-8"
