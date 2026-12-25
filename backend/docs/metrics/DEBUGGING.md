Plan: debugging mq_async.py with breakpoints

Goal

Set up a local environment for debugging mq_async.py that allows:
- Using breakpoints (pdb/IDE debugger)
- Analysing batch processing performance
- Tracking message processing errors
- Checking how the 2-tier device caching works
- Understanding the overall data flow

Prerequisites

- RabbitMQ must be running (to receive messages)
- Redis must be running (for device caching)
- PostgreSQL with data (for device queries)
- Test device data in the database

Strategy: multi-level debugging

Level 1: Preparing the environment

1.1. Starting the dependencies with Docker Compose

# Start only the infrastructure services (without django)
cd /Users/bakhodir/Projects/GRMS
docker compose up -d postgres redis rabbitmq mqtt-broker

1.2. Setting up environment variables

Create a .env.debug file for the local run:
# Database
POSTGRES_HOST=localhost
POSTGRES_PORT=5433
POSTGRES_DB=grms
POSTGRES_USER=postgres
POSTGRES_PASSWORD=postgres

# Redis
REDIS_HOST=localhost
REDIS_PORT=6379

# RabbitMQ
RABBIT_LOGIN=guest
RABBIT_PASSWORD=guest
RABBIT_HOST=localhost
RABBIT_PORT=5672

# Django
DJANGO_SECRET_KEY=your-secret-key
DJANGO_DEBUG=True
DJANGO_SETTINGS_MODULE=config.settings

1.3. Loading the environment variables

export $(cat backend/.env.debug | xargs)

Level 2: Enabling DEBUG logging

2.1. Temporarily change the logging level in mq_async.py

File: backend/apps/core/management/commands/mq_async.py

Add after line 78 (logger = logging.getLogger("core")):
logger = logging.getLogger("core")
# TEMPORARY, for debugging: set the DEBUG level
logger.setLevel(logging.DEBUG)

# Add a handler with a detailed format
debug_handler = logging.StreamHandler()
debug_handler.setLevel(logging.DEBUG)
debug_formatter = logging.Formatter(
    '%(levelname)s %(asctime)s [%(name)s:%(lineno)d] %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
debug_handler.setFormatter(debug_formatter)
logger.addHandler(debug_handler)

Effect: all logger.debug() calls are printed with the line of code.

2.2. Add performance metrics

Add after the imports:
import time
from collections import defaultdict

# Metrics for debugging
batch_processing_times = defaultdict(list)
device_cache_stats = {"memory_hits": 0, "redis_hits": 0, "db_hits": 0}

Level 3: Debugging with breakpoints

3.1. Using Python pdb (the built-in debugger)

Key places for breakpoints:

1. Start of batch processing (line 260):
async def process_batch(self, batch: list[aio_pika.IncomingMessage]):
    import pdb; pdb.set_trace()  # BREAKPOINT 1: processing starts
    logger.debug(f"[{self.queue_name}] Processing batch: {len(batch)} messages")

2. Message validation (line 274):
for message in batch:
    try:
        import pdb; pdb.set_trace()  # BREAKPOINT 2: validation of each message
        device, msg = await validate_body(message.body)

3. Device caching (line 87 in get_device):
async def get_device(device_id: str, tenant_id=None) -> DeviceType | None:
    import pdb; pdb.set_trace()  # BREAKPOINT 3: cache check
    current_time = get_mil_sec() // 1000

4. Batch telemetry processing (line 293):
if telemetry_batch:
    try:
        import pdb; pdb.set_trace()  # BREAKPOINT 4: telemetry processing
        data_only = [(d, t, data) for d, t, data, _ in telemetry_batch]

3.2. Using an IDE debugger (VS Code / PyCharm)

VS Code Launch Configuration (backend/.vscode/launch.json):
{
  "version": "0.2.0",
  "configurations": [
    {
      "name": "Debug mq_async",
      "type": "python",
      "request": "launch",
      "program": "${workspaceFolder}/apps/core/management/commands/mq_async.py",
      "console": "integratedTerminal",
      "cwd": "${workspaceFolder}",
      "env": {
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "POSTGRES_HOST": "localhost",
        "POSTGRES_PORT": "5433",
        "REDIS_HOST": "localhost",
        "REDIS_PORT": "6379",
        "RABBIT_HOST": "localhost",
        "RABBIT_PORT": "5672"
      },
      "justMyCode": false
    }
  ]
}

PyCharm Run Configuration:
- Script path: /Users/bakhodir/Projects/GRMS/backend/apps/core/management/commands/mq_async.py
- Working directory: /Users/bakhodir/Projects/GRMS/backend
- Environment variables: load from .env.debug

Level 4: Specific debugging tools

4.1. Profiling batch processing

Add a decorator that measures time:
def timing_decorator(func_name):
    def decorator(func):
        async def wrapper(*args, **kwargs):
            start = time.perf_counter()
            result = await func(*args, **kwargs)
            elapsed = time.perf_counter() - start
            batch_processing_times[func_name].append(elapsed)
            logger.info(f"[TIMING] {func_name}: {elapsed:.4f}s")
            return result
        return wrapper
    return decorator

# Apply to the batch functions
@timing_decorator("sync_telemetry_batch")
async def timed_sync_telemetry_batch(data):
    return await sync_telemetry_batch_async(data)

4.2. Tracking device cache statistics

Modify the get_device function (line 87):
async def get_device(device_id: str, tenant_id=None) -> DeviceType | None:
    logger.debug(f"[CACHE] Getting device: {device_id}")

    # Tier 1: Memory cache
    current_time = get_mil_sec() // 1000
    cache_entry = _DEVICE_MEMORY_CACHE.get(device_id)
    if cache_entry and (current_time - cache_entry["cached_at"]) < _MEMORY_CACHE_TTL:
        device_cache_stats["memory_hits"] += 1
        logger.debug(f"[CACHE] Memory HIT for {device_id} | Stats: {device_cache_stats}")
        return cache_entry["data"]

    # Tier 2: Redis cache
    cache_key = f"prs_msg:device_cache:{device_id}"
    cached_device_raw = await redis_client.get(cache_key)
    cached_device = cached_device_raw.decode("utf-8") if isinstance(cached_device_raw, bytes) else None

    if cached_device:
        device_cache_stats["redis_hits"] += 1
        logger.debug(f"[CACHE] Redis HIT for {device_id} | Stats: {device_cache_stats}")
        data = json.loads(cached_device)
        _update_memory_cache(device_id, data)
        return data

    # Tier 3: Database
    device_cache_stats["db_hits"] += 1
    logger.debug(f"[CACHE] Database query for {device_id} | Stats: {device_cache_stats}")
    # ... the rest of the code

4.3. Tracking errors and requeue

Modify acknowledge_messages (line 353):
async def acknowledge_messages(self, batch: list, message_status: dict):
    success_count = 0
    failure_requeue_count = 0
    failure_no_requeue_count = 0

    for message in batch:
        try:
            status = message_status.get(message.delivery_tag, "failure_requeue")

            if status == "success":
                await message.ack()
                success_count += 1
            elif status == "failure_requeue":
                await message.nack(requeue=True)
                failure_requeue_count += 1
                logger.warning(f"[ACK] Message {message.delivery_tag} REQUEUED")
            else:
                await message.nack(requeue=False)
                failure_no_requeue_count += 1
                logger.error(f"[ACK] Message {message.delivery_tag} REJECTED (no requeue)")

        except Exception as e:
            logger.error(f"[ACK] Failed to ack/nack message {message.delivery_tag}: {e}")

    logger.info(
        f"[ACK SUMMARY] Success: {success_count}, "
        f"Requeue: {failure_requeue_count}, "
        f"Rejected: {failure_no_requeue_count}"
    )

Level 5: Running and debugging

5.1. Running locally with logs

cd /Users/bakhodir/Projects/GRMS/backend
python apps/core/management/commands/mq_async.py

5.2. Running with pdb

cd /Users/bakhodir/Projects/GRMS/backend
python -m pdb apps/core/management/commands/mq_async.py

PDB commands:
- n (next) - next line
- s (step) - step into the function
- c (continue) - continue to the next breakpoint
- p variable - print the value of a variable
- pp variable - pretty-print a variable
- l - show the current code
- w - show the call stack
- q - quit

5.3. Generating test messages

Use sim_message.py to create test messages:
cd /Users/bakhodir/Projects/GRMS/backend
./manage.py shell

# In the shell
from apps.core.management.commands.sim_message import Command
cmd = Command()
# Send a test telemetry message
cmd.telemetry(value=25.5, device_id="00136d0a-f59b-4049-a35d-01bf86b07d3e")

Level 6: Analysing the results

6.1. Performance metrics

After several batches have been processed, add to shutdown_gracefully:
async def shutdown_gracefully(self):
    logger.info("Shutting down gracefully...")

    # Print the statistics
    logger.info("=" * 60)
    logger.info("PERFORMANCE METRICS:")
    for func_name, times in batch_processing_times.items():
        if times:
            avg_time = sum(times) / len(times)
            max_time = max(times)
            min_time = min(times)
            logger.info(f"  {func_name}:")
            logger.info(f"    Avg: {avg_time:.4f}s, Min: {min_time:.4f}s, Max: {max_time:.4f}s")

    logger.info("CACHE STATISTICS:")
    total_requests = sum(device_cache_stats.values())
    if total_requests > 0:
        logger.info(f"  Total requests: {total_requests}")
        logger.info(f"  Memory hits: {device_cache_stats['memory_hits']} ({device_cache_stats['memory_hits']/total_requests*100:.1f}%)")
        logger.info(f"  Redis hits: {device_cache_stats['redis_hits']} ({device_cache_stats['redis_hits']/total_requests*100:.1f}%)")
        logger.info(f"  DB hits: {device_cache_stats['db_hits']} ({device_cache_stats['db_hits']/total_requests*100:.1f}%)")
    logger.info("=" * 60)

    # The rest of the shutdown code...

6.2. Checking the data flow

Add message tracing:
# At the start of validate_body (line 137)
async def validate_body(body: bytes):
    msg = json.loads(body)
    logger.debug(f"[FLOW] Received message: topic={msg.get('topic')}, device={msg.get('sourceDeviceUUID')}")
    device = await get_device(msg.get("sourceDeviceUUID"))
    if not device:
        logger.error(f"[FLOW] Device not found: {msg.get('sourceDeviceUUID')}")
        raise ValueError(f"Device not found: {msg.get('sourceDeviceUUID')}")
    logger.debug(f"[FLOW] Device validated: {device['name']} (tenant={device['tenant_id']})")
    return device, msg

Critical files for debugging

1. Main file: backend/apps/core/management/commands/mq_async.py
2. Device cache: backend/apps/core/management/mq/device_cache.py
3. Batch handlers:
  - backend/apps/core/management/mq/telemetry.py
  - backend/apps/core/management/mq/attributes.py
  - backend/apps/core/management/mq/state_device_batch_async.py
4. Configuration: backend/config/settings/components/logging.py (LOGGING)
5. Simulation: backend/apps/core/management/commands/sim_message.py

Order of execution

1. ✅ Start the infrastructure (postgres, redis, rabbitmq)
2. ✅ Load test data (devices, tenant)
3. ✅ Set up .env.debug with the right parameters
4. ✅ Add DEBUG logging to mq_async.py
5. ✅ Add performance metrics and cache statistics
6. ✅ Set breakpoints in the key places
7. ✅ Run mq_async.py locally with an IDE debugger
8. ✅ Generate test messages with sim_message.py
9. ✅ Analyse the logs and metrics
10. ✅ Iterate: add breakpoints in the problem spots

Alternative approaches

Approach A: An async profiler (for production)

Use aiomonitor to attach to the running process:
import aiomonitor
aiomonitor.start_monitor(loop=asyncio.get_event_loop(), port=50101)

Approach B: Structured logging (for production)

Replace plain logs with structured JSON logs:
import structlog
logger = structlog.get_logger()
logger.info("batch_processed", batch_size=len(batch), duration=elapsed)

Approach C: Debugging in Docker with a remote debugger

Use debugpy to attach VS Code to the process in the container:
import debugpy
debugpy.listen(("0.0.0.0", 5678))
logger.info("Waiting for debugger attach...")
debugpy.wait_for_client()

Expected results

After completing the plan you will be able to:
- ✅ Set breakpoints and step through the code
- ✅ See detailed logs of all operations (batch, cache, db)
- ✅ Measure the processing time of each batch
- ✅ Track the hit rate of the device cache (memory/redis/db)
- ✅ Understand why messages are requeued or rejected
- ✅ Analyse the full data flow from RabbitMQ to the database
