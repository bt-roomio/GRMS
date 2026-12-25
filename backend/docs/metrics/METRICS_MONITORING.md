# Gateway device monitoring

## Overview

The gateway monitoring system collects metrics on the status of devices and exports them to Prometheus through the `/metrics` endpoint.

## Configuration

### Environment variables

#### 1. `DJANGO_IS_MONITORING_GATEWAYS`

**Description**: Turns gateway device monitoring on or off

**Values**:
- `True`, `true`, `1`, `yes` - monitoring is on (default)
- `False`, `false`, `0`, `no` - monitoring is off

**Example**:
```bash
# In the .env file
DJANGO_IS_MONITORING_GATEWAYS=True

# Or in docker-compose.yml
environment:
  - DJANGO_IS_MONITORING_GATEWAYS=True
```

**Effect**:
- If `False`, the `update_device_metrics()` function does nothing
- Metrics are not updated on requests to `/metrics`

---

#### 2. `DJANGO_MONITORING_EXCLUDED_GATEWAYS`

**Description**: A list of UUIDs of gateway devices to exclude from monitoring

**Format**: UUIDs separated by commas or spaces

**Examples**:
```bash
# Comma-separated
DJANGO_MONITORING_EXCLUDED_GATEWAYS=14a2bd4b-6f3d-405e-910a-04feb36bb70e,47aef21b-6cc9-4ec5-8573-1a6f491940c0

# Space-separated
DJANGO_MONITORING_EXCLUDED_GATEWAYS="14a2bd4b-6f3d-405e-910a-04feb36bb70e 47aef21b-6cc9-4ec5-8573-1a6f491940c0"

# Mixed format (works)
DJANGO_MONITORING_EXCLUDED_GATEWAYS="14a2bd4b-6f3d-405e-910a-04feb36bb70e, 47aef21b-6cc9-4ec5-8573-1a6f491940c0"
```

**Effect**:
- Devices from the list do not get into the metrics
- Their status (online/offline) is not tracked

---

## Metrics

### 1. `devices_offline_total`

**Type**: Gauge
**Description**: Status of each gateway device (0 = online, 1 = offline)
**Labels**:
- `tenant_id` - tenant UUID
- `tenant_name` - tenant name
- `device_id` - device UUID

**Example in Prometheus**:
```promql
# All offline devices
devices_offline_total{device_id="14a2bd4b-6f3d-405e-910a-04feb36bb70e"} 1.0

# All online devices
devices_offline_total{device_id="47aef21b-6cc9-4ec5-8573-1a6f491940c0"} 0.0
```

**Queries for Grafana**:
```promql
# Number of offline devices by tenant
sum by (tenant_name) (devices_offline_total)

# List of offline devices
devices_offline_total == 1

# Percentage of offline devices
(sum(devices_offline_total) / count(devices_offline_total)) * 100
```

---

### 2. `offline_gateway_devices_count`

**Type**: Gauge
**Description**: Total number of offline gateway devices
**Labels**: none

**Example in Prometheus**:
```promql
offline_gateway_devices_count 3.0
```

**Queries for Grafana**:
```promql
# Plain number
offline_gateway_devices_count

# Alert if more than 5 devices are offline
offline_gateway_devices_count > 5
```

---

## Usage examples

### Scenario 1: Monitoring all devices

```bash
# .env
DJANGO_IS_MONITORING_GATEWAYS=True
DJANGO_MONITORING_EXCLUDED_GATEWAYS=
```

**Result**:
- All active gateway devices are monitored
- All offline devices get into the metrics

---

### Scenario 2: Excluding test devices

```bash
# .env
DJANGO_IS_MONITORING_GATEWAYS=True
DJANGO_MONITORING_EXCLUDED_GATEWAYS=14a2bd4b-6f3d-405e-910a-04feb36bb70e,47aef21b-6cc9-4ec5-8573-1a6f491940c0
```

**Result**:
- Devices `14a2bd4b-6f3d-405e-910a-04feb36bb70e` and `47aef21b-6cc9-4ec5-8573-1a6f491940c0` do not get into the metrics
- The other devices are monitored as usual

---

### Scenario 3: Turning monitoring off completely

```bash
# .env
DJANGO_IS_MONITORING_GATEWAYS=False
```

**Result**:
- Monitoring is completely off
- Metrics are not updated
- The middleware returns right away on a request to `/metrics`

---

## Logging

### Log levels

```python
# Monitoring is off
logger.debug("Gateway device monitoring is disabled (DJANGO_IS_MONITORING_GATEWAYS=False)")

# Excluded devices
logger.debug("Excluded gateways: %s (%s)", len(excluded_gateways), excluded_gateways)

# Error
logger.exception("Failed to update metrics")
```

### Viewing the logs

```bash
# Docker
docker compose logs -f backend | grep -iE "metrics|gateways"

# Locally
tail -f logs/django.log | grep -iE "metrics|gateways"
```

---

## Troubleshooting

### Metrics are not updated

**Problem**: The metrics show old values

**Solution**:
1. Check `DJANGO_IS_MONITORING_GATEWAYS=True`
2. Restart the backend: `docker compose restart backend`
3. Check the logs: `docker compose logs backend | grep "Failed to update metrics"`
4. Clear the old metrics: `rm -f /tmp/prometheus_multiproc/gauge_*.db`

---

### A device is not excluded

**Problem**: A device from `DJANGO_MONITORING_EXCLUDED_GATEWAYS` is still in the metrics

**Solution**:
1. Make sure the UUID is right (the full UUID, not a short id)
2. Check the format: UUIDs separated by commas or spaces
3. Restart the backend after changing .env
4. Look for "Excluded gateways" in the logs (written at the DEBUG level)

**Check**:
```bash
# Open the Django shell
docker exec -it django python manage.py shell

# Check the settings
from django.conf import settings
print(settings.DJANGO_MONITORING_EXCLUDED_GATEWAYS)
# Should return: ['uuid1', 'uuid2', ...]
```

---

### Metrics are delayed

**Problem**: After `device.status` changes the metrics are not updated at once

**Solution**: This was fixed by changing `multiprocess_mode` from `max` to `mostrecent`

**Check**:
```bash
# Make sure metrics.py uses mostrecent
grep "multiprocess_mode" apps/main/metrics.py
# Should be: multiprocess_mode="mostrecent"
```

---

## Internals

### Files

- `apps/main/metrics.py` - Main metrics logic
- `apps/main/middlewares/device.py` - Middleware that updates the metrics
- `config/settings/components/monitoring.py` - Configuration

### Algorithm

1. **Request to `/metrics`**
   ```
   ↓
   DeviceMetricsMiddleware.__call__()
   ↓
   update_device_metrics()
   ```

2. **Settings check**
   ```python
   if not settings.DJANGO_IS_MONITORING_GATEWAYS:
       return  # Exit without updating
   ```

3. **Clearing the metrics**
   ```python
   _clear_metrics():
       - Get all gateway devices
       - Leave out DJANGO_MONITORING_EXCLUDED_GATEWAYS
       - Set all metrics to 0
   ```

4. **Updating the metrics**
   ```python
   _update_device_status_metrics():
       - Get the offline gateway devices
       - Leave out DJANGO_MONITORING_EXCLUDED_GATEWAYS
       - Set the metrics of offline devices to 1
       - Count the total number of offline devices
   ```

---

## Testing

### Manual testing

```bash
# 1. Get the list of gateway devices
docker exec -it django python manage.py shell -c "
from main.models import Device
gateways = Device.objects.filter(is_active=True, additional_info__gateway=True)
for gw in gateways:
    print(f'{gw.id} | {gw.name} | Status: {gw.status}')
"

# 2. Change the status of a device
docker exec -it django python manage.py shell -c "
from main.models import Device
device = Device.objects.get(id='YOUR_DEVICE_UUID')
device.status = False  # or True
device.save()
"

# 3. Check the metrics
curl http://localhost:8000/metrics | grep offline_gateway

# 4. Change the status again and check right away
# The metrics must update instantly!
```

---

## Changelog

### v2.0 (Current)
- ✅ Added support for `DJANGO_IS_MONITORING_GATEWAYS`
- ✅ Added support for `DJANGO_MONITORING_EXCLUDED_GATEWAYS`
- ✅ Fixed the delay in updating metrics (`mostrecent` instead of `max`)
- ✅ Added logging of excluded devices
- ✅ Added the aggregated metric `offline_gateway_devices_count`

### v1.0
- Basic monitoring of gateway devices
- The `devices_offline_total` metric
- Used `multiprocess_mode="max"` (the delay problem)
