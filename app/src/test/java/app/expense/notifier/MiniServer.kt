package app.expense.notifier

import java.net.InetAddress
import java.net.ServerSocket

data class Reply(val status: Int, val body: ByteArray = ByteArray(0), val setCookie: String? = null)

data class Seen(val method: String, val path: String, val cookie: String?, val contentType: String?, val body: String, val appHeader: String? = null, val headers: Map<String, String> = emptyMap())

/** A tiny HTTP server on a plain socket (the JDK's own server is not visible to Android unit tests). */
class MiniServer(private val handler: (Seen) -> Reply) {
    private val socket = ServerSocket(0, 50, InetAddress.getByName("127.0.0.1"))
    val port: Int get() = socket.localPort
    val requests = java.util.concurrent.CopyOnWriteArrayList<Seen>()

    private val thread = Thread {
        while (!socket.isClosed) {
            try {
                socket.accept().use { client ->
                    val input = client.getInputStream().bufferedReader(Charsets.ISO_8859_1)
                    val requestLine = input.readLine() ?: return@use
                    var cookie: String? = null
                    var contentType: String? = null
                    var appHeader: String? = null
                    var length = 0
                    val headers = mutableMapOf<String, String>()
                    while (true) {
                        val line = input.readLine()
                        if (line.isNullOrEmpty()) break
                        val value = line.substringAfter(":").trim()
                        headers[line.substringBefore(":").trim().lowercase()] = value
                        when {
                            line.startsWith("Cookie:", ignoreCase = true) -> cookie = value
                            line.startsWith("Content-Type:", ignoreCase = true) -> contentType = value
                            line.startsWith("X-Expense-App:", ignoreCase = true) -> appHeader = value
                            line.startsWith("Content-Length:", ignoreCase = true) -> length = value.toInt()
                        }
                    }
                    val body = CharArray(length).also { input.read(it, 0, length) }.concatToString()
                    val parts = requestLine.split(" ")
                    val seen = Seen(parts[0], parts[1], cookie, contentType, body, appHeader, headers)
                    requests.add(seen)
                    val reply = handler(seen)
                    val cookieHeader = reply.setCookie?.let { "Set-Cookie: $it\r\n" } ?: ""
                    val head = "HTTP/1.1 ${reply.status} X\r\nContent-Length: ${reply.body.size}\r\n$cookieHeader" + "Connection: close\r\n\r\n"
                    client.getOutputStream().apply { write(head.toByteArray(Charsets.ISO_8859_1)); write(reply.body); flush() }
                }
            } catch (e: java.io.IOException) {
                // the socket was closed or the client went away
            }
        }
    }.apply { isDaemon = true; start() }

    fun stop() = socket.close()
}
