package com.syncore.siso

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.net.Uri
import android.net.http.SslCertificate
import android.os.Build
import java.io.ByteArrayInputStream
import java.security.MessageDigest
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * 노트북 서버 주소와, 사용자가 믿기로 한 노트북 인증서 지문(TOFU)을 기억한다.
 * 행사장 노트북은 자체 서명 인증서를 쓰므로, 처음 본 인증서는 지문을 보여 주고 사용자가 허락할 때만 저장한다.
 */
object Server {
    /** 앱 메뉴·주소 화면에 보이는 버전 표시. 예: "앱 버전 1.0.2 (고객)" */
    fun versionLabel(): String {
        val role = when (BuildConfig.ROLE) { "customer" -> "고객"; "owner" -> "사장님"; "counter" -> "카운터"; else -> BuildConfig.ROLE }
        return "앱 버전 ${BuildConfig.VERSION_NAME} ($role)"
    }

    private const val PREFS = "siso_server"
    private const val KEY_BASE = "base_url"
    private const val KEY_MOVED = "moved_public_104"

    /** 기본 서버: 공개 시연 서버(진짜 인증서). 웹 공개 링크와 같은 데이터를 쓴다. */
    const val PUBLIC_BASE = "https://siso-demo.onrender.com"

    /** 저장된 주소. 1.0.4부터 기본은 공개 서버이고, 예전 앱에서 넘어오면 한 번 공개 서버로 옮긴다(메뉴에서 노트북으로 바꿀 수 있음). */
    fun base(ctx: Context): String {
        val p = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        if (!p.getBoolean(KEY_MOVED, false)) {
            p.edit().putString(KEY_BASE, PUBLIC_BASE).putBoolean(KEY_MOVED, true).apply()
        }
        return p.getString(KEY_BASE, null) ?: PUBLIC_BASE
    }

    fun saveBase(ctx: Context, base: String) {
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(KEY_BASE, base).putBoolean(KEY_MOVED, true).apply()
    }

    fun isPublic(base: String?) = base != null && base.trimEnd('/').equals(PUBLIC_BASE, true)

    /** 노트북(같은 와이파이) 주소인가: IPv4 또는 localhost. 이런 주소만 자체 서명 인증서 지문(TOFU)으로 믿는다. */
    fun isLanHost(host: String?): Boolean {
        val h = host?.lowercase()?.trim('[', ']') ?: return false
        return h == "localhost" || IPV4.matches(h)
    }

    /** "10.237.59.21:8443" → "https://10.237.59.21:8443". http:// 를 직접 쓰면 그대로 둔다. 잘못되면 null. */
    fun normalize(input: String): String? {
        var s = input.trim().trimEnd('/')
        if (s.isEmpty()) return null
        if (!s.startsWith("http://", true) && !s.startsWith("https://", true)) s = "https://$s"
        val uri = Uri.parse(s)
        val scheme = uri.scheme?.lowercase() ?: return null
        val host = uri.host ?: return null
        if (host.isBlank() || host.contains(' ')) return null
        val h = if (host.contains(':')) "[$host]" else host
        if (!isLanHost(host)) {  // 공개 서버 같은 인터넷 주소: 기본 포트(443·80)면 포트를 붙이지 않는다
            val def = if (scheme == "https") 443 else 80
            return if (uri.port > 0 && uri.port != def) "$scheme://${h.lowercase()}:${uri.port}" else "$scheme://${h.lowercase()}"
        }
        val port = if (uri.port > 0) uri.port else if (scheme == "https") 8443 else 8000
        return "$scheme://$h:$port"
    }

    fun isHttps(base: String) = base.startsWith("https://", true)

    private val IPV4 = Regex("^(25[0-5]|2[0-4]\\d|1?\\d?\\d)(\\.(25[0-5]|2[0-4]\\d|1?\\d?\\d)){3}$")

    /**
     * 설치 페이지 딥링크의 server 값. "호스트:포트"만 받는다(호스트는 IPv4 또는 localhost, 포트는 숫자).
     * 맞으면 https 기준 주소("https://호스트:포트"), 아니면 null(무시).
     */
    fun fromDeepLink(value: String?): String? {
        val v = value?.trim() ?: return null
        val i = v.lastIndexOf(':')
        if (i <= 0) return null
        val host = v.substring(0, i).lowercase()
        val port = v.substring(i + 1)
        if (port.isEmpty() || port.length > 5 || !port.all { it in '0'..'9' }) return null
        val p = port.toInt()
        if (p !in 1..65535) return null
        if (host != "localhost" && !IPV4.matches(host)) return null
        return "https://$host:$p"
    }

    /** "host:port" (기본 포트 포함) */
    fun hostPort(url: String): String? {
        val uri = Uri.parse(url)
        val host = uri.host ?: return null
        val port = when {
            uri.port > 0 -> uri.port
            uri.scheme.equals("https", true) -> 443
            uri.scheme.equals("http", true) -> 80
            else -> return null
        }
        return "${host.lowercase()}:$port"
    }

    fun sameServer(ctx: Context, url: String?): Boolean {
        val b = base(ctx) ?: return false
        if (url == null) return false
        val u = Uri.parse(url)
        return u.scheme.equals(Uri.parse(b).scheme, true) && hostPort(url) == hostPort(b)
    }

    // ── 인증서 지문 ──────────────────────────────────────
    private fun pinKey(hostPort: String) = "pin:$hostPort"

    fun pinned(ctx: Context, hostPort: String): String? =
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(pinKey(hostPort), null)

    fun pin(ctx: Context, hostPort: String, fingerprint: String) {
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(pinKey(hostPort), fingerprint).apply()
    }

    fun fingerprint(cert: X509Certificate): String =
        MessageDigest.getInstance("SHA-256").digest(cert.encoded).joinToString(":") { "%02X".format(it) }

    fun x509(cert: SslCertificate): X509Certificate? {
        if (Build.VERSION.SDK_INT >= 29) cert.x509Certificate?.let { return it }
        val bytes = SslCertificate.saveState(cert)?.getByteArray("x509-certificate") ?: return null
        return CertificateFactory.getInstance("X.509").generateCertificate(ByteArrayInputStream(bytes)) as X509Certificate
    }

    /**
     * 처음 보거나 바뀐 인증서를 사용자에게 보여 주고, '이 노트북 인증서 믿기'를 누를 때만 저장한다.
     * onResult(true) 면 저장까지 끝난 상태.
     */
    fun askTrust(activity: Activity, hostPort: String, cert: X509Certificate, onResult: (Boolean) -> Unit) {
        val fp = fingerprint(cert)
        val old = pinned(activity, hostPort)
        val fmt = SimpleDateFormat("yyyy-MM-dd", Locale.KOREA)
        val subject = cert.subjectX500Principal.name.split(",").firstOrNull { it.trim().startsWith("CN=") }
            ?.substringAfter("CN=") ?: cert.subjectX500Principal.name
        val expired = cert.notAfter.before(Date())
        val msg = buildString {
            if (old != null) {
                append("⚠ 이 서버의 인증서가 전에 믿기로 한 것과 달라요.\n")
                append("노트북에서 인증서를 다시 만들었다면(IP가 바뀌었을 때 등) 정상이에요. ")
                append("그렇지 않다면 다른 기기일 수 있으니 취소하세요.\n\n")
            } else {
                append("SISO 서버를 켠 노트북이 직접 만든 인증서예요. 발표 노트북이 맞을 때만 믿어 주세요.\n\n")
            }
            append("서버: $hostPort\n")
            append("발급 대상: $subject\n")
            append("유효기간: ${fmt.format(cert.notBefore)} ~ ${fmt.format(cert.notAfter)}")
            if (expired) append(" (만료됨)")
            append("\n\nSHA-256 지문:\n$fp")
        }
        if (activity.isFinishing) { onResult(false); return }
        AlertDialog.Builder(activity)
            .setTitle(if (old != null) "인증서가 바뀌었어요" else "노트북 인증서 확인")
            .setMessage(msg)
            .setCancelable(false)
            .setPositiveButton("이 노트북 인증서 믿기") { _, _ -> pin(activity, hostPort, fp); onResult(true) }
            .setNegativeButton("취소") { _, _ -> onResult(false) }
            .show()
    }
}
