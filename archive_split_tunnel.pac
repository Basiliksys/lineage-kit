// Lineage Kit Split-Tunnel PAC (Proxy Auto-Config)
// Only blocked archive domains use the proxy; all other traffic goes DIRECT at full speed.
function FindProxyForURL(url, host) {
  var h = (host || "").toLowerCase();
  var proxied = [
    "pamyat-naroda.ru",
    "obd-memorial.ru",
    "podvignaroda.ru",
    "yandex.ru",
    "ya.ru",
    "cgamos.ru",
    "garf.ru",
    "rgia.su",
    "rgada.info",
    "vgd.ru",
    "forum.vgd.ru",
    "gwar.mil.ru",
    "rusneb.ru"
  ];
  for (var i = 0; i < proxied.length; i++) {
    var d = proxied[i];
    if (h === d || dnsDomainIs(h, "." + d)) {
      return "SOCKS5 127.0.0.1:1080; DIRECT";
    }
  }
  return "DIRECT";
}
