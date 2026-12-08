import threading
import websocket

from config.settings import settings
from services.logger_service import logger


class ARIService:
    """Manages Asterisk REST Interface (ARI) WebSocket connections and media streaming setup."""

    def __init__(self):
        self.host = getattr(settings, "ARI_HOST", "127.0.0.1")
        self.port = getattr(settings, "ARI_PORT", 8088)
        self.user = getattr(settings, "ARI_USER", "stt_service")
        self.password = getattr(settings, "ARI_PASS", "your_secure_ari_password")

        self.app_name = getattr(settings, "STT_APP_NAME")
        self.ws_url = f"ws://{self.host}:{self.port}/ari/events?api_key={self.user}:{self.password}&app={self.app_name}"
        self.auth = (self.user, self.password)

        self._ws_thread = None
        self._ws = None
        self._stop_event = threading.Event()
        self._connected = False

        # Keepalive / reconnect tuning
        self.ping_interval = 30  # seconds between keepalive pings
        self.ping_timeout = 10  # seconds to wait for pong before dropping
        self.reconnect_min_delay = 1  # first retry delay (seconds)
        self.reconnect_max_delay = 30  # backoff cap (seconds)

    # WebSocket Event Callbacks
    def _on_ws_open(self, ws):
        self._connected = True
        logger.info(f"ARI Stasis App '{self.app_name}' successfully registered!")

    def _on_ws_error(self, ws, error):
        logger.error(f"ARI WebSocket Error: {error}")

    def _on_ws_close(self, ws, close_status_code, close_msg):
        logger.warning(
            f"ARI WebSocket Connection Closed (code={close_status_code}, msg={close_msg})."
        )

    # Connection & Service Handlers
    def _run_websocket(self):
        """Maintains an active WebSocket Stasis connection to register application in Asterisk.

        Reconnects with exponential backoff; the delay resets after every
        successful connection so a one-off drop (e.g. Asterisk reload) is
        retried quickly.
        """
        delay = self.reconnect_min_delay
        while not self._stop_event.is_set():
            self._connected = False
            try:
                logger.info(
                    f"Connecting ARI Stasis WebSocket for app '{self.app_name}'..."
                )
                self._ws = websocket.WebSocketApp(
                    self.ws_url,
                    on_open=self._on_ws_open,
                    on_error=self._on_ws_error,
                    on_close=self._on_ws_close,
                )
                # Pings detect half-open/dead connections that would otherwise
                # leave run_forever() blocked forever without any error.
                self._ws.run_forever(
                    ping_interval=self.ping_interval,
                    ping_timeout=self.ping_timeout,
                )
            except Exception:
                logger.exception("ARI WebSocket connection failed")

            if self._stop_event.is_set():
                break

            # Connection was up, so this is a fresh drop: retry fast
            if self._connected:
                delay = self.reconnect_min_delay

            logger.info(f"Reconnecting ARI WebSocket in {delay}s...")
            if self._stop_event.wait(timeout=delay):
                break
            delay = min(delay * 2, self.reconnect_max_delay)

    def start(self):
        """Starts the ARI WebSocket connection in a background daemon thread."""
        if self._ws_thread and self._ws_thread.is_alive():
            logger.warning("ARI Service thread is already running.")
            return

        self._stop_event.clear()
        self._ws_thread = threading.Thread(
            target=self._run_websocket, daemon=True, name="ari_stasis_ws"
        )
        self._ws_thread.start()

    def stop(self, timeout: float = 5.0):
        """Stops the ARI WebSocket connection and cleans up the background thread."""
        if not self._ws_thread or not self._ws_thread.is_alive():
            logger.warning("ARI Service is not running.")
            return

        logger.info("Stopping ARI Service...")
        self._stop_event.set()

        # Close active WebSocket connection to break out of run_forever()
        if self._ws:
            self._ws.close()

        # Join the thread to ensure complete shutdown
        self._ws_thread.join(timeout=timeout)
        if self._ws_thread.is_alive():
            logger.warning("ARI Service thread did not exit cleanly within timeout.")
        else:
            logger.info("ARI Service stopped successfully.")

        self._ws = None
        self._ws_thread = None