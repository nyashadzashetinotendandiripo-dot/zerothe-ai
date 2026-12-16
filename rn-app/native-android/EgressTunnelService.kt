package ai.zerothebot.app.accessibility

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.util.Base64
import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.io.InputStream
import java.io.OutputStream
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket
import java.net.URL
import java.net.URLEncoder
import java.security.SecureRandom
import java.util.concurrent.ConcurrentHashMap
import javax.net.ssl.SSLSocket
import javax.net.ssl.SSLSocketFactory

/**
 * One-tap home connection: keeps ONE outbound authenticated WebSocket to
 * the ZerotheBot server. The server gateway sends "open host:port" stream
 * requests; we dial them from this phone's own internet connection and
 * relay bytes both ways, so Bot browsers exit via the phone's
 * residential/mobile IP. Runs as a foreground service in the background —
 * the screen is never touched (this is not Device Bridge).
 */
class EgressTunnelService : Service() {
    companion object {
        @Volatile var running: Boolean = false
        @Volatile var connected: Boolean = false
        private const val CHANNEL = "zerothebot-egress"
        private const val NOTIF_ID = 4201
        private const val PREFS = "zerothebot-egress"
    }

    private val streams = ConcurrentHashMap<Long, Socket>()
    private val writeLock = Any()
    @Volatile private var stopRequested = false
    private var wsSocket: Socket? = null
    private var wsOut: OutputStream? = null
    private val random = SecureRandom()

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val prefs = getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val base = intent?.getStringExtra("baseUrl") ?: prefs.getString("baseUrl", "") ?: ""
        val token = intent?.getStringExtra("token") ?: prefs.getString("token", "") ?: ""
        if (base.isEmpty() || token.isEmpty()) {
            stopSelf()
            return START_NOT_STICKY
        }
        prefs.edit().putString("baseUrl", base).putString("token", token).putBoolean("on", true).apply()
        startForegroundWithNotification()
        if (!running) {
            running = true
            stopRequested = false
            Thread({ connectLoop(base, token) }, "egress-ws").start()
        }
        return START_STICKY
    }

    override fun onDestroy() {
        stopRequested = true
        running = false
        connected = false
        try { wsSocket?.close() } catch (e: Exception) { }
        for (s in streams.values) try { s.close() } catch (e: Exception) { }
        streams.clear()
        super.onDestroy()
    }

    private fun startForegroundWithNotification() {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= 26) {
            val ch = NotificationChannel(CHANNEL, "Home connection", NotificationManager.IMPORTANCE_LOW)
            ch.description = "Keeps your Bots browsing through this phone's internet"
            nm.createNotificationChannel(ch)
        }
        val builder = if (Build.VERSION.SDK_INT >= 26) {
            Notification.Builder(this, CHANNEL)
        } else {
            @Suppress("DEPRECATION") Notification.Builder(this)
        }
        val notif = builder
            .setContentTitle("Home connection on")
            .setContentText("Your Bots browse through this phone's internet")
            .setSmallIcon(applicationInfo.icon)
            .setOngoing(true)
            .build()
        try {
            if (Build.VERSION.SDK_INT >= 29) {
                startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
            } else {
                startForeground(NOTIF_ID, notif)
            }
        } catch (e: Exception) {
            try { startForeground(NOTIF_ID, notif) } catch (ignored: Exception) { }
        }
    }

    // ------------------------------------------------------------- websocket
    private fun connectLoop(base: String, token: String) {
        var attempt = 0
        while (!stopRequested) {
            try {
                runConnection(base, token)
                attempt = 0
            } catch (e: Exception) {
                // fall through to backoff below
            } finally {
                connected = false
                try { wsSocket?.close() } catch (e: Exception) { }
                wsSocket = null
                wsOut = null
                for (s in streams.values) try { s.close() } catch (e: Exception) { }
                streams.clear()
            }
            if (stopRequested) break
            attempt += 1
            val delay = minOf(30000L, 2000L shl minOf(attempt, 4))
            try { Thread.sleep(delay) } catch (e: InterruptedException) { break }
        }
        running = false
    }

    private fun runConnection(base: String, token: String) {
        val url = URL(base)
        val secure = url.protocol.equals("https", ignoreCase = true)
        val host = url.host
        val port = when {
            url.port > 0 -> url.port
            secure -> 443
            else -> 80
        }
        val socket: Socket = if (secure) {
            val ss = SSLSocketFactory.getDefault().createSocket(host, port) as SSLSocket
            val params = ss.sslParameters
            params.endpointIdentificationAlgorithm = "HTTPS"
            ss.sslParameters = params
            ss.connect(InetSocketAddress(host, port), 20000)
            ss.startHandshake()
            ss
        } else {
            val s = Socket()
            s.connect(InetSocketAddress(host, port), 20000)
            s
        }
        wsSocket = socket
        val inp: InputStream = BufferedInputStream(socket.getInputStream(), 32768)
        val out: OutputStream = BufferedOutputStream(socket.getOutputStream(), 32768)
        wsOut = out

        val keyBytes = ByteArray(16)
        random.nextBytes(keyBytes)
        val key = Base64.encodeToString(keyBytes, Base64.NO_WRAP)
        val tokenEnc = URLEncoder.encode(token, "UTF-8")
        val hostHeader = if (url.port > 0) "$host:${url.port}" else host
        val req = StringBuilder()
        req.append("GET /api/egress/tunnel?_token=").append(tokenEnc).append("&token=").append(tokenEnc).append(" HTTP/1.1\r\n")
        req.append("Host: ").append(hostHeader).append("\r\n")
        req.append("Upgrade: websocket\r\n")
        req.append("Connection: Upgrade\r\n")
        req.append("Sec-WebSocket-Key: ").append(key).append("\r\n")
        req.append("Sec-WebSocket-Version: 13\r\n")
        req.append("Authorization: Bearer ").append(token).append("\r\n")
        req.append("\r\n")
        out.write(req.toString().toByteArray(Charsets.US_ASCII))
        out.flush()

        // Read handshake response headers.
        val headerBuf = StringBuilder()
        var prevCR = false
        while (true) {
            val b = inp.read()
            if (b == -1) throw IllegalStateException("closed during handshake")
            val c = b.toChar()
            headerBuf.append(c)
            if (prevCR && c == '\n' && headerBuf.endsWith("\r\n\r\n")) break
            prevCR = (c == '\r')
        }
        if (!headerBuf.contains("101")) throw IllegalStateException("handshake rejected: ${headerBuf.lineSequence().firstOrNull() ?: ""}")
        connected = true

        // Frame loop.
        val buf = ByteArray(65536)
        while (!stopRequested && !socket.isClosed) {
            val b1 = inp.read()
            if (b1 == -1) break
            val b2 = inp.read()
            if (b2 == -1) break
            val opcode = b1 and 0x0F
            val masked = (b2 and 0x80) != 0
            var len = (b2 and 0x7F).toLong()
            if (len == 126L) {
                val hi = inp.read(); val lo = inp.read()
                if (hi == -1 || lo == -1) break
                len = ((hi shl 8) or lo).toLong()
            } else if (len == 127L) {
                var v = 0L
                var i = 0
                while (i < 8) {
                    val x = inp.read()
                    if (x == -1) break
                    v = (v shl 8) or x.toLong()
                    i++
                }
                len = v
            }
            var maskKey: ByteArray? = null
            if (masked) {
                maskKey = ByteArray(4)
                readFully(inp, maskKey, 4)
            }
            val payload = ByteArray(len.toInt())
            if (len > 0) readFully(inp, payload, len.toInt())
            if (maskKey != null) {
                for (i in payload.indices) payload[i] = (payload[i].toInt() xor maskKey[i % 4].toInt()).toByte()
            }
            when (opcode) {
                0x8 -> break
                0x9 -> sendFrame(0xA, ByteArray(0))
                0x1 -> handleText(String(payload, Charsets.UTF_8))
                0x2, 0x0 -> handleBinary(payload)
            }
        }
    }

    private fun readFully(inp: InputStream, buf: ByteArray, n: Int) {
        var off = 0
        while (off < n) {
            val r = inp.read(buf, off, n - off)
            if (r == -1) throw IllegalStateException("eof")
            off += r
        }
    }

    private fun sendFrame(opcode: Int, payload: ByteArray) {
        val out = wsOut ?: return
        val mask = ByteArray(4)
        random.nextBytes(mask)
        synchronized(writeLock) {
            out.write((0x80 or opcode).toByte())
            val len = payload.size
            when {
                len < 126 -> out.write((0x80 or len).toByte())
                len <= 0xFFFF -> {
                    out.write((0x80 or 126).toByte())
                    out.write((len shr 8).toByte())
                    out.write(len.toByte())
                }
                else -> {
                    out.write((0x80 or 127).toByte())
                    for (shift in 56 downTo 0 step 8) out.write(((len.toLong() shr shift) and 0xFF).toByte())
                }
            }
            out.write(mask)
            val masked = ByteArray(payload.size)
            for (i in payload.indices) masked[i] = (payload[i].toInt() xor mask[i % 4].toInt()).toByte()
            out.write(masked)
            out.flush()
        }
    }

    private fun sendText(msg: JSONObject) {
        sendFrame(0x1, msg.toString().toByteArray(Charsets.UTF_8))
    }

    private fun sendBinaryStream(sid: Long, chunk: ByteArray, off: Int, len: Int) {
        val frame = ByteArray(8 + len)
        for (i in 0 until 8) frame[i] = ((sid shr (56 - 8 * i)) and 0xFF).toByte()
        System.arraycopy(chunk, off, frame, 8, len)
        sendFrame(0x2, frame)
    }

    // --------------------------------------------------------------- protocol
    private fun handleText(text: String) {
        val msg = try { JSONObject(text) } catch (e: Exception) { return }
        when (msg.optString("t")) {
            "ping" -> sendText(JSONObject().put("t", "pong"))
            "close" -> closeStream(msg.optLong("id", -1), notify = false)
            "open" -> {
                val sid = msg.optLong("id", -1)
                val host = msg.optString("host", "")
                val port = msg.optInt("port", 0)
                Thread({ openStream(sid, host, port) }, "egress-dial").start()
            }
        }
    }

    private fun handleBinary(payload: ByteArray) {
        if (payload.size < 8) return
        var sid = 0L
        for (i in 0 until 8) sid = (sid shl 8) or (payload[i].toLong() and 0xFF)
        val sock = streams[sid] ?: return
        try {
            val out = sock.getOutputStream()
            out.write(payload, 8, payload.size - 8)
            out.flush()
        } catch (e: Exception) {
            closeStream(sid, notify = true)
        }
    }

    private fun targetRefused(host: String): Boolean {
        // Never dial private/loopback/link-local space: the tunnel must not
        // become a way to probe the user's home network.
        return try {
            val addrs = InetAddress.getAllByName(host)
            addrs.any { it.isLoopbackAddress || it.isLinkLocalAddress || it.isSiteLocalAddress || it.isAnyLocalAddress }
        } catch (e: Exception) {
            true
        }
    }

    private fun openStream(sid: Long, host: String, port: Int) {
        if (sid < 0 || host.isEmpty() || port <= 0 || targetRefused(host)) {
            sendText(JSONObject().put("t", "err").put("id", sid).put("e", "destination refused"))
            return
        }
        val sock = Socket()
        try {
            sock.tcpNoDelay = true
            sock.connect(InetSocketAddress(host, port), 15000)
        } catch (e: Exception) {
            sendText(JSONObject().put("t", "err").put("id", sid).put("e", (e.message ?: "dial failed").take(120)))
            try { sock.close() } catch (ignored: Exception) { }
            return
        }
        streams[sid] = sock
        sendText(JSONObject().put("t", "ok").put("id", sid))
        Thread({
            try {
                val inp = sock.getInputStream()
                val buf = ByteArray(16384)
                while (true) {
                    val r = inp.read(buf)
                    if (r == -1) break
                    sendBinaryStream(sid, buf, 0, r)
                }
            } catch (e: Exception) {
                // closed below
            } finally {
                closeStream(sid, notify = true)
            }
        }, "egress-relay").start()
    }

    private fun closeStream(sid: Long, notify: Boolean) {
        val sock = streams.remove(sid) ?: return
        try { sock.close() } catch (e: Exception) { }
        if (notify) {
            try { sendText(JSONObject().put("t", "close").put("id", sid)) } catch (e: Exception) { }
        }
    }
}
