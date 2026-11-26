# -*- coding: utf-8 -*-
"""
OpenStack log message templates (oslo.log style).

Each template: (category, level, program, logger, context, has_instance, message, tags)
  context: 'req'  -> "[None req-<uuid> <user_id> <project_id> - - default default]"
           'sys'  -> "[None req-<uuid> - - - - - -]"
           'none' -> "[-]"
  tags   : which scenario may emit it. 'gen' = normal background noise.

Messages are modelled on real upstream messages of nova / neutron / cinder /
keystone / placement / oslo.messaging / oslo.db / keystonemiddleware
(2024.1 - 2025.1 era). Placeholders in {braces} are filled by the generator.
"""

PROG_GROUP = {
    'nova-api': 'nova_api',
    'nova-compute': 'nova_compute',
    'nova-scheduler': 'nova_scheduler',
    'nova-conductor': 'nova_scheduler',
    'placement-api': 'nova_scheduler',
    'keystone': 'keystone',
    'neutron-server': 'neutron',
    'neutron-openvswitch-agent': 'neutron',
    'neutron-l3-agent': 'neutron',
    'neutron-dhcp-agent': 'neutron',
    'cinder-api': 'cinder',
    'cinder-scheduler': 'cinder',
    'cinder-volume': 'cinder',
    'cinder-backup': 'cinder',
}

AMQP_UNREACH = ("[{conn}] AMQP server on {ctlip}:5672 is unreachable: [Errno 104] Connection reset by peer. "
                "Trying again in {retry} seconds.: ConnectionResetError: [Errno 104] Connection reset by peer")
AMQP_REFUSED = ("[{conn}] AMQP server on {ctlip}:5672 is unreachable: [Errno 111] ECONNREFUSED. "
                "Trying again in {retry} seconds.: ConnectionRefusedError: [Errno 111] ECONNREFUSED")
AMQP_RECOV = "[{conn}] A recoverable connection/channel error occurred, trying to reconnect: [Errno 104] Connection reset by peer"
MSG_TIMEOUT = "Timed out waiting for a reply to message ID {msgid}"
DB_LOST = ("Database connection was found disconnected; reconnecting: oslo_db.exception.DBConnectionError: "
           "(pymysql.err.OperationalError) (2013, 'Lost connection to MySQL server during query')")
DB_POOL = ("QueuePool limit of size {pool} overflow {ovf} reached, connection timed out, timeout 30.00 "
           "(Background on this error at: https://sqlalche.me/e/20/3o7r)")
DB_REFUSED = ("(pymysql.err.OperationalError) (2003, \"Can't connect to MySQL server on '10.40.0.10' "
              "([Errno 111] Connection refused)\")")
DB_WSREP = "(pymysql.err.OperationalError) (1047, 'WSREP has not yet prepared node for application use')"
DB_GONE = "(pymysql.err.OperationalError) (2006, \"MySQL server has gone away (BrokenPipeError(32, 'Broken pipe'))\")"
TLS = ("SSL exception connecting to https://keystone-int.cloud.internal:5000/v3/auth/tokens: "
       "HTTPSConnectionPool(host='keystone-int.cloud.internal', port=5000): Max retries exceeded with url: "
       "/v3/auth/tokens (Caused by SSLError(SSLCertVerificationError(1, '[SSL: CERTIFICATE_VERIFY_FAILED] "
       "certificate verify failed: certificate has expired (_ssl.c:1010)')))")

T = []


def t(cat, lvl, prog, logger, ctx, inst, msg, tags='gen'):
    T.append((cat, lvl, prog, logger, ctx, inst, msg, frozenset(tags.split())))


# ---------------------------------------------------------------- ERRORS ---
# timeout
t('timeout', 'ERROR', 'nova-compute', 'nova.compute.manager', 'sys', 0,
  "Error updating resources for node {host}.: oslo_messaging.exceptions.MessagingTimeout: " + MSG_TIMEOUT, 'gen rabbit upgrade hostdown')
t('timeout', 'ERROR', 'nova-compute', 'nova.servicegroup.drivers.db', 'none', 0,
  "Unexpected error while reporting service status: oslo_messaging.exceptions.MessagingTimeout: " + MSG_TIMEOUT, 'rabbit upgrade')
t('timeout', 'ERROR', 'nova-compute', 'nova.compute.manager', 'req', 1,
  "Timeout waiting for ['network-vif-plugged-{port}'] for instance with vm_state building and task_state spawning. "
  "Event states are: network-vif-plugged-{port}: timed out after 300.00 seconds: eventlet.timeout.Timeout: 300 seconds", 'gen rabbit ovs')
t('timeout', 'ERROR', 'nova-compute', 'nova.virt.libvirt.driver', 'req', 1,
  "Failed to start libvirt guest: libvirt.libvirtError: Timed out during operation: cannot acquire state change lock "
  "(held by monitor=remoteDispatchDomainGetBlockInfo)", 'gen libvirt')
t('timeout', 'ERROR', 'nova-compute', 'nova.compute.manager', 'sys', 0,
  "Error updating resources for node {host}.: libvirt.libvirtError: Timed out during operation: cannot acquire state change lock "
  "(held by monitor=remoteDispatchDomainMemoryStats)", 'libvirt')
t('timeout', 'ERROR', 'nova-compute', 'nova.compute.manager', 'sys', 0,
  "Error updating resources for node {host}.: libvirt.libvirtError: Cannot recv data: Connection reset by peer", 'hw')
t('timeout', 'ERROR', 'nova-api', 'nova.api.openstack.wsgi', 'req', 0,
  "Unexpected exception in API method: oslo_messaging.exceptions.MessagingTimeout: " + MSG_TIMEOUT, 'gen rabbit upgrade hostdown')
t('timeout', 'ERROR', 'nova-api', 'keystonemiddleware.auth_token', 'none', 0,
  "Unable to validate token: Request to https://keystone-int.cloud.internal:5000/v3/auth/tokens timed out", 'gen memcache')
t('timeout', 'ERROR', 'nova-conductor', 'nova.conductor.manager', 'req', 0,
  "Failed to schedule instances: oslo_messaging.exceptions.MessagingTimeout: " + MSG_TIMEOUT, 'gen rabbit regress')
t('timeout', 'ERROR', 'nova-conductor', 'nova.compute.rpcapi', 'req', 1,
  "Timed out waiting for compute {host} to acknowledge build_and_run_instance: oslo_messaging.exceptions.MessagingTimeout: " + MSG_TIMEOUT, 'regress hostdown libvirt')
t('timeout', 'ERROR', 'nova-scheduler', 'nova.scheduler.client.report', 'req', 0,
  "Failed to retrieve allocation candidates from placement API for filters: {{'resources': {{'VCPU': {fvcpu}, 'MEMORY_MB': {fmb}, "
  "'DISK_GB': {fdisk}}}}}\nGot 504: <html><body><h1>504 Gateway Time-out</h1>\nThe server didn't respond in time.\n</body></html>.", 'gen galera')
t('timeout', 'ERROR', 'neutron-openvswitch-agent', 'neutron.plugins.ml2.drivers.openvswitch.agent.ovs_neutron_agent', 'none', 0,
  "Failed reporting state!: oslo_messaging.exceptions.MessagingTimeout: " + MSG_TIMEOUT, 'gen rabbit upgrade')
t('timeout', 'ERROR', 'neutron-l3-agent', 'neutron.agent.l3.agent', 'none', 0,
  "Failed synchronizing routers due to RPC error: oslo_messaging.exceptions.MessagingTimeout: " + MSG_TIMEOUT, 'gen rabbit l3')
t('timeout', 'ERROR', 'neutron-dhcp-agent', 'neutron.agent.dhcp.agent', 'none', 0,
  "Failed reporting state!: oslo_messaging.exceptions.MessagingTimeout: " + MSG_TIMEOUT, 'rabbit upgrade')
t('timeout', 'ERROR', 'neutron-server', 'neutron.plugins.ml2.plugin', 'req', 0,
  "Timed out waiting for port {port} to become ACTIVE after binding on host {host}", 'gen ovs')
t('timeout', 'ERROR', 'cinder-scheduler', 'cinder.scheduler.flows.create_volume', 'req', 0,
  "Failed to run task cinder.scheduler.flows.create_volume.ScheduleCreateVolumeTask;volume:create: " + MSG_TIMEOUT, 'gen rabbit')
t('timeout', 'ERROR', 'cinder-volume', 'cinder.volume.manager', 'sys', 0,
  "Unable to retrieve volume stats for backend rbd-ceph: rados.TimedOut: [errno 110] RADOS timed out (error connecting to the cluster)", 'gen ceph')
t('timeout', 'ERROR', 'keystone', 'keystone.server.flask.application', 'none', 0,
  "An unexpected error prevented the server from fulfilling your request: timed out", 'gen memcache')

# db_connection
t('db_connection', 'ERROR', 'nova-api', 'oslo_db.sqlalchemy.engines', 'none', 0, DB_LOST, 'gen galera upgrade')
t('db_connection', 'ERROR', 'nova-api', 'nova.api.openstack.wsgi', 'req', 0,
  "Unexpected exception in API method: sqlalchemy.exc.TimeoutError: " + DB_POOL, 'galera')
t('db_connection', 'ERROR', 'nova-api', 'oslo_db.api', 'req', 0,
  "DB exceeded retry limit.: oslo_db.exception.DBConnectionError: " + DB_REFUSED, 'galera upgrade')
t('db_connection', 'ERROR', 'neutron-server', 'neutron.pecan_wsgi.hooks.translation', 'req', 0,
  "GET failed.: sqlalchemy.exc.TimeoutError: " + DB_POOL, 'galera')
t('db_connection', 'ERROR', 'neutron-server', 'neutron.pecan_wsgi.hooks.translation', 'req', 0,
  "POST failed.: sqlalchemy.exc.TimeoutError: " + DB_POOL, 'galera')
t('db_connection', 'ERROR', 'neutron-server', 'oslo_db.sqlalchemy.engines', 'none', 0, DB_LOST, 'gen galera')
t('db_connection', 'ERROR', 'neutron-server', 'oslo_db.api', 'none', 0,
  "DB exceeded retry limit.: oslo_db.exception.DBDeadlock: (pymysql.err.OperationalError) (1213, "
  "'Deadlock found when trying to get lock; try restarting transaction')", 'gen galera')
t('db_connection', 'ERROR', 'keystone', 'keystone.server.flask.application', 'none', 0, DB_GONE, 'gen galera')
t('db_connection', 'ERROR', 'keystone', 'oslo_db.sqlalchemy.engines', 'none', 0, DB_LOST, 'gen galera upgrade')
t('db_connection', 'ERROR', 'cinder-api', 'cinder.api.middleware.fault', 'req', 0,
  "Caught error: <class 'oslo_db.exception.DBConnectionError'> (pymysql.err.OperationalError) (2013, "
  "'Lost connection to MySQL server during query')", 'gen galera')
t('db_connection', 'ERROR', 'cinder-scheduler', 'oslo_db.sqlalchemy.engines', 'none', 0, DB_LOST, 'gen galera')
t('db_connection', 'ERROR', 'nova-conductor', 'oslo_db.sqlalchemy.engines', 'none', 0, DB_LOST, 'gen galera upgrade')
t('db_connection', 'ERROR', 'nova-conductor', 'nova.conductor.manager', 'req', 1,
  "Failed to update instance: oslo_db.exception.DBConnectionError: " + DB_WSREP, 'galera')
t('db_connection', 'ERROR', 'placement-api', 'placement.fault_wrap', 'req', 0,
  "Placement API unexpected error: " + DB_WSREP, 'galera')
t('db_connection', 'ERROR', 'placement-api', 'placement.fault_wrap', 'req', 0,
  "Placement API unexpected error: QueuePool limit of size {pool} overflow {ovf} reached, connection timed out, timeout 30.00", 'galera')

# resource_exhausted
t('resource_exhausted', 'ERROR', 'nova-conductor', 'nova.conductor.manager', 'req', 0,
  "Failed to schedule instances: nova.exception_Remote.NoValidHost_Remote: No valid host was found. There are not enough hosts available.", 'nvh')
t('resource_exhausted', 'ERROR', 'nova-conductor', 'nova.scheduler.utils', 'req', 1,
  "Setting instance to ERROR state.: nova.exception.NoValidHost: No valid host was found. There are not enough hosts available.", 'nvh')
t('resource_exhausted', 'ERROR', 'nova-compute', 'nova.compute.manager', 'req', 1,
  "Build of instance {inst} was re-scheduled: Insufficient compute resources: Free memory {free}.00 MB < requested {fmb} MB.", 'nvh')
t('resource_exhausted', 'ERROR', 'cinder-scheduler', 'cinder.scheduler.flows.create_volume', 'req', 0,
  "Failed to run task cinder.scheduler.flows.create_volume.ScheduleCreateVolumeTask;volume:create: No valid backend was found. "
  "No weighed backends available", 'cinderfull')
t('resource_exhausted', 'ERROR', 'neutron-server', 'neutron.pecan_wsgi.hooks.translation', 'req', 0,
  "POST failed.: neutron_lib.exceptions.IpAddressGenerationFailure: No more IP addresses available on network {net}.", 'ipx')
t('resource_exhausted', 'ERROR', 'nova-compute', 'nova.compute.manager', 'req', 1,
  "Instance failed to spawn: nova.exception.PortBindingFailed: Binding failed for port {port}, please check neutron logs for more information.", 'ipx')

# quota_exceeded
t('quota_exceeded', 'ERROR', 'nova-api', 'nova.api.openstack.compute.servers', 'req', 0,
  "Quota exceeded for instances: Requested 1, but already used {q_inst_u} of {q_inst_l} instances", 'quota')
t('quota_exceeded', 'ERROR', 'nova-api', 'nova.api.openstack.compute.servers', 'req', 0,
  "Quota exceeded for cores: Requested {fvcpu}, but already used {q_cores_u} of {q_cores_l} cores", 'quota')
t('quota_exceeded', 'ERROR', 'nova-api', 'nova.api.openstack.compute.servers', 'req', 0,
  "Quota exceeded for ram: Requested {fmb}, but already used {q_ram_u} of {q_ram_l} ram", 'quota')
t('quota_exceeded', 'ERROR', 'cinder-api', 'cinder.volume.flows.api.create_volume', 'req', 0,
  "Quota exceeded for {projid}, tried to create {vsize}G volume ({q_gb_u}G of {q_gb_l}G already consumed).", 'quotacinder')
t('quota_exceeded', 'ERROR', 'cinder-api', 'cinder.api.openstack.wsgi', 'req', 0,
  "VolumeLimitExceeded: Maximum number of volumes allowed ({q_vol_l}) exceeded for quota 'volumes'.", 'quotacinder')
t('quota_exceeded', 'ERROR', 'neutron-server', 'neutron.pecan_wsgi.hooks.translation', 'req', 0,
  "POST failed.: neutron_lib.exceptions.OverQuota: Quota exceeded for resources: ['port'].", 'quotaneutron')
t('quota_exceeded', 'ERROR', 'neutron-server', 'neutron.pecan_wsgi.hooks.translation', 'req', 0,
  "POST failed.: neutron_lib.exceptions.OverQuota: Quota exceeded for resources: ['floatingip'].", 'quotaneutron')

# auth_failure
t('auth_failure', 'ERROR', 'keystone', 'keystone.server.flask.application', 'sys', 0,
  "Authorization failed. The request you have made requires authentication. from {cip}", 'gen cred')
t('auth_failure', 'ERROR', 'keystone', 'keystone.server.flask.application', 'sys', 0,
  "Authorization failed. The request you have made requires authentication. from {cip}", 'gen')
t('auth_failure', 'ERROR', 'keystone', 'keystone.auth.plugins.application_credential', 'sys', 0,
  "Unable to authenticate application credential {acid}: Application credential has expired. from {cip}", 'cred')
t('auth_failure', 'ERROR', 'keystone', 'keystone.server.flask.application', 'sys', 0,
  "Could not find user: {svc}.", 'gen')
t('auth_failure', 'ERROR', 'keystone', 'keystone.auth.core', 'sys', 0,
  "Failed to validate token: The request you have made requires authentication.", 'gen memcache')
t('auth_failure', 'ERROR', 'keystone', 'keystone.identity.backends.sql', 'sys', 0,
  "User {user} is disabled. from {cip}", 'gen')
t('auth_failure', 'ERROR', 'nova-api', 'keystonemiddleware.auth_token', 'none', 0,
  "Unable to validate token: Identity server rejected authorization necessary to fetch token data", 'gen memcache')
t('auth_failure', 'ERROR', 'nova-api', 'keystonemiddleware.auth_token', 'none', 0,
  "Bad response code while validating token: 503", 'memcache')
t('auth_failure', 'ERROR', 'neutron-server', 'keystonemiddleware.auth_token', 'none', 0,
  "Unable to validate token: Identity server rejected authorization necessary to fetch token data", 'gen memcache')
t('auth_failure', 'ERROR', 'neutron-server', 'keystonemiddleware.auth_token', 'none', 0,
  "Bad response code while validating token: 503", 'memcache')
t('auth_failure', 'ERROR', 'cinder-api', 'keystonemiddleware.auth_token', 'none', 0,
  "Unable to validate token: Identity server rejected authorization necessary to fetch token data", 'gen memcache')
t('auth_failure', 'ERROR', 'nova-api', 'keystonemiddleware.auth_token', 'none', 0, "Unable to validate token: " + TLS, 'tls')
t('auth_failure', 'ERROR', 'neutron-server', 'keystonemiddleware.auth_token', 'none', 0, "Unable to validate token: " + TLS, 'tls')
t('auth_failure', 'ERROR', 'cinder-api', 'keystonemiddleware.auth_token', 'none', 0, "Unable to validate token: " + TLS, 'tls')
t('auth_failure', 'ERROR', 'placement-api', 'keystonemiddleware.auth_token', 'none', 0, "Unable to validate token: " + TLS, 'tls')
t('auth_failure', 'ERROR', 'keystone', 'keystone.server.flask.application', 'sys', 0,
  "Authorization failed. The request you have made requires authentication. from {ctlip}", 'tls')

# network_error
t('network_error', 'ERROR', 'neutron-server', 'neutron.plugins.ml2.managers', 'req', 0,
  "Failed to bind port {port} on host {host} for vnic_type normal using segments [{{'id': '{seg}', 'network_type': 'vxlan', "
  "'physical_network': None, 'segmentation_id': {vni}, 'network_id': '{net}'}}]", 'gen ovs')
t('network_error', 'ERROR', 'neutron-dhcp-agent', 'neutron.agent.dhcp.agent', 'none', 0, "Unable to enable dhcp for {net}.", 'gen l3 rabbit')
t('network_error', 'ERROR', 'neutron-l3-agent', 'neutron.agent.l3.agent', 'none', 0, "Failed to process compatible router: {router}", 'gen l3')
t('network_error', 'ERROR', 'neutron-l3-agent', 'neutron.agent.l3.ha', 'none', 0,
  "Router {router} transition to master failed: keepalived process for router exited unexpectedly", 'l3')
t('network_error', 'ERROR', 'neutron-openvswitch-agent', 'neutron.plugins.ml2.drivers.openvswitch.agent.ovs_neutron_agent', 'none', 0,
  "Error while processing VIF ports: RuntimeError: ovs-vsctl: unix:/run/openvswitch/db.sock: database connection failed (Connection refused)", 'gen ovs')
t('network_error', 'ERROR', 'nova-compute', 'nova.compute.manager', 'req', 1,
  "Failed to allocate network(s): nova.exception.VirtualInterfaceCreateException: Virtual Interface creation failed", 'gen ovs rabbit')
t('network_error', 'ERROR', 'nova-compute', 'nova.compute.manager', 'req', 1,
  "Instance failed to spawn: nova.exception.PortBindingFailed: Binding failed for port {port}, please check neutron logs for more information.", 'gen ovs')
t('network_error', 'ERROR', 'nova-compute', 'oslo.messaging._drivers.impl_rabbit', 'none', 0, AMQP_UNREACH, 'rabbit')
t('network_error', 'ERROR', 'nova-compute', 'oslo.messaging._drivers.impl_rabbit', 'none', 0, AMQP_REFUSED, 'rabbit upgrade')
t('network_error', 'ERROR', 'neutron-openvswitch-agent', 'oslo.messaging._drivers.impl_rabbit', 'none', 0, AMQP_UNREACH, 'rabbit')
t('network_error', 'ERROR', 'neutron-server', 'oslo.messaging._drivers.impl_rabbit', 'none', 0, AMQP_UNREACH, 'rabbit')
t('network_error', 'ERROR', 'neutron-l3-agent', 'oslo.messaging._drivers.impl_rabbit', 'none', 0, AMQP_UNREACH, 'rabbit')
t('network_error', 'ERROR', 'nova-conductor', 'oslo.messaging._drivers.impl_rabbit', 'none', 0, AMQP_UNREACH, 'rabbit')
t('network_error', 'ERROR', 'nova-scheduler', 'oslo.messaging._drivers.impl_rabbit', 'none', 0, AMQP_REFUSED, 'rabbit upgrade')
t('network_error', 'ERROR', 'nova-api', 'oslo.messaging._drivers.impl_rabbit', 'none', 0, AMQP_UNREACH, 'rabbit')
t('network_error', 'ERROR', 'cinder-volume', 'oslo.messaging._drivers.impl_rabbit', 'none', 0, AMQP_UNREACH, 'rabbit')
t('network_error', 'ERROR', 'cinder-scheduler', 'oslo.messaging._drivers.impl_rabbit', 'none', 0, AMQP_REFUSED, 'rabbit upgrade')
t('network_error', 'ERROR', 'keystone', 'oslo.messaging._drivers.impl_rabbit', 'none', 0, AMQP_UNREACH, 'rabbit')
t('network_error', 'ERROR', 'nova-compute', 'nova.compute.manager', 'sys', 0,
  "Error updating resources for node {host}.: keystoneauth1.exceptions.connection.SSLError: " + TLS, 'tls')
t('network_error', 'ERROR', 'neutron-openvswitch-agent', 'neutron.notifiers.nova', 'none', 0,
  "Failed to notify nova on events: keystoneauth1.exceptions.connection.SSLError: " + TLS, 'tls')
t('network_error', 'ERROR', 'neutron-server', 'neutron.notifiers.nova', 'none', 0,
  "Failed to notify nova on events: keystoneauth1.exceptions.connection.SSLError: " + TLS, 'tls')

# scheduler_error
t('scheduler_error', 'ERROR', 'nova-conductor', 'nova.scheduler.utils', 'req', 1,
  "Setting instance to ERROR state.: nova.exception.MaxRetriesExceeded: Exceeded maximum number of retries. Exhausted all hosts "
  "available for retrying build failures for instance {inst}.", 'gen nvh ovs libvirt rabbit hostdown regress')
t('scheduler_error', 'ERROR', 'nova-conductor', 'nova.conductor.manager', 'req', 1,
  "Error from last host: {host} (node {host}.cloud.internal): ['Traceback (most recent call last):\\n', '  File "
  "\"/usr/lib/python3/dist-packages/nova/compute/manager.py\", line 2615, in _build_and_run_instance\\n', "
  "'nova.exception.RescheduledException: Build of instance {inst} was re-scheduled: internal error: process exited while "
  "connecting to monitor\\n']", 'gen libvirt hostdown')
t('scheduler_error', 'ERROR', 'nova-scheduler', 'nova.scheduler.client.report', 'req', 0,
  "Unable to submit allocation for instance {inst} (409 {{\"errors\": [{{\"status\": 409, \"title\": \"Conflict\", \"detail\": "
  "\"There was a conflict when trying to complete your request.\\n\\n consumer generation conflict - expected null but got 1  \", "
  "\"code\": \"placement.concurrent_update\", \"request_id\": \"req-{uuid}\"}}]}})", 'gen nvh regress')
t('scheduler_error', 'ERROR', 'nova-scheduler', 'nova.scheduler.client.report', 'req', 0,
  "Failed to save allocation for {inst}. Got HTTP 409: {{\"errors\": [{{\"status\": 409, \"title\": \"Conflict\", \"detail\": "
  "\"There was a conflict when trying to complete your request.\\n\\n Unable to allocate inventory: Unable to create allocation "
  "for 'MEMORY_MB' on resource provider '{rp}'. The requested amount would exceed the capacity.  \", \"code\": "
  "\"placement.undefined_code\", \"request_id\": \"req-{uuid}\"}}]}}", 'nvh')

# io_error
t('io_error', 'ERROR', 'cinder-volume', 'cinder.volume.drivers.rbd', 'none', 0, "Error connecting to ceph cluster.", 'gen ceph')
t('io_error', 'ERROR', 'cinder-volume', 'cinder.volume.manager', 'req', 0, "Failed to copy image {img} to volume: {vol}", 'gen ceph')
t('io_error', 'ERROR', 'cinder-volume', 'cinder.volume.manager', 'req', 0,
  "Unable to delete busy volume {vol}: rbd.ImageBusy: [errno 16] RBD image is busy (error removing image)", 'gen')
t('io_error', 'ERROR', 'cinder-volume', 'cinder.volume.flows.manager.create_volume', 'req', 0,
  "Volume {vol}: create failed: rados.TimedOut: [errno 110] RADOS timed out (error connecting to the cluster)", 'ceph')
t('io_error', 'ERROR', 'cinder-backup', 'cinder.backup.manager', 'req', 0,
  "Backup id {bk}: create failed: rbd.Timeout: [errno 110] RBD operation timeout (error diffing image)", 'gen ceph rebal')
t('io_error', 'ERROR', 'nova-compute', 'nova.virt.block_device', 'req', 1,
  "Driver failed to attach volume {vol} at /dev/vdb: libvirt.libvirtError: internal error: unable to execute QEMU command "
  "'blockdev-add': error connecting: Connection timed out", 'gen ceph')
t('io_error', 'ERROR', 'nova-compute', 'nova.compute.manager', 'req', 1,
  "Failed to detach volume {vol} from /dev/vdb: nova.exception.DeviceDetachFailed: Device detach failed for vdb: Run out of "
  "attempts to detach the device vdb from instance {inst}. The device is still attached to the guest.", 'gen')
t('io_error', 'ERROR', 'nova-compute', 'nova.virt.libvirt.driver', 'none', 0,
  "Error from libvirt while getting domain info for instance-{hexn}: [Error Code 1] internal error: client socket is closed", 'hw')
t('io_error', 'ERROR', 'nova-compute', 'nova.compute.manager', 'req', 1,
  "Error trying to reschedule: nova.exception.InstanceNotRunning: Instance {inst} is not running.", 'hostdown')
t('io_error', 'ERROR', 'nova-api', 'nova.compute.api', 'req', 1,
  "Failed to evacuate instance from host {host}: nova.exception.ComputeServiceInUse: Compute service of {host} is still in use.", 'hostdown')
t('io_error', 'ERROR', 'nova-compute', 'nova.virt.libvirt.driver', 'req', 1,
  "Failed to snapshot image: rbd.Timeout: [errno 110] RBD operation timeout (error creating snapshot b'snap' from b'{inst}_disk')", 'ceph rebal')

# CRITICAL (service crashes); category is the root cause class
t('db_connection', 'CRITICAL', 'nova-conductor', 'nova', 'none', 0,
  "Unhandled error: oslo_db.exception.DBConnectionError: " + DB_REFUSED, 'galera')
t('db_connection', 'CRITICAL', 'neutron-server', 'neutron', 'none', 0,
  "Unhandled error: oslo_db.exception.DBConnectionError: " + DB_REFUSED, 'galera')
t('db_connection', 'CRITICAL', 'nova-api', 'nova', 'none', 0,
  "Unhandled error: oslo_db.exception.DBError: (pymysql.err.OperationalError) (1054, \"Unknown column 'instances.compute_id' in "
  "'field list'\")", 'upgrade')
t('db_connection', 'CRITICAL', 'neutron-server', 'neutron', 'none', 0,
  "Unhandled error: oslo_db.exception.DBError: (pymysql.err.ProgrammingError) (1146, \"Table 'neutron.ml2_port_binding_levels' "
  "doesn't exist\")", 'upgrade')
t('timeout', 'CRITICAL', 'nova-compute', 'nova', 'none', 0,
  "Unhandled error: oslo_messaging.exceptions.MessagingTimeout: " + MSG_TIMEOUT, 'rabbit upgrade')
t('timeout', 'CRITICAL', 'neutron-openvswitch-agent', 'neutron', 'none', 0,
  "Unhandled error: oslo_messaging.exceptions.MessagingTimeout: " + MSG_TIMEOUT, 'rabbit')
t('timeout', 'CRITICAL', 'nova-compute', 'nova', 'none', 0,
  "Unhandled error: libvirt.libvirtError: Failed to connect socket to '/var/run/libvirt/libvirt-sock': Connection refused", 'libvirt')
t('io_error', 'CRITICAL', 'cinder-volume', 'cinder', 'none', 0,
  "Unhandled error: rados.TimedOut: [errno 110] RADOS timed out (error connecting to the cluster)", 'ceph')
t('timeout', 'CRITICAL', 'keystone', 'keystone', 'none', 0,
  "Unhandled error: pymemcache.exceptions.MemcacheUnexpectedCloseError", 'memcache')

# -------------------------------------------------------------- WARNINGS ---
# slow_response
t('slow_response', 'WARNING', 'nova-compute', 'oslo_service.loopingcall', 'none', 0,
  "Function 'nova.servicegroup.drivers.db.DbDriver._report_state' run outlasted interval by {secs} sec", 'gen libvirt cpu')
t('slow_response', 'WARNING', 'nova-compute', 'oslo_concurrency.lockutils', 'sys', 0,
  "Lock \"compute_resources\" acquired by \"nova.compute.resource_tracker.ResourceTracker.instance_claim\" :: waited {secs}s", 'gen libvirt cpu')
t('slow_response', 'WARNING', 'nova-compute', 'nova.compute.manager', 'req', 1,
  "Took {secs} seconds to spawn the instance on the hypervisor.", 'gen cpu ceph')
t('slow_response', 'WARNING', 'neutron-openvswitch-agent', 'oslo_service.loopingcall', 'none', 0,
  "Function 'neutron.plugins.ml2.drivers.openvswitch.agent.ovs_neutron_agent.OVSNeutronAgent._report_state' run outlasted interval by {secs} sec", 'gen ovs rabbit')
t('slow_response', 'WARNING', 'neutron-l3-agent', 'oslo_service.loopingcall', 'none', 0,
  "Function 'neutron.agent.l3.agent.L3NATAgentWithStateReport._report_state' run outlasted interval by {secs} sec", 'gen l3')
t('slow_response', 'WARNING', 'neutron-server', 'neutron.wsgi', 'req', 0,
  "{cip} \"GET /v2.0/ports?device_id={inst} HTTP/1.1\" status: 200  len: {len} time: {rtime}", 'gen load galera')
t('slow_response', 'WARNING', 'neutron-server', 'neutron.wsgi', 'req', 0,
  "{cip} \"GET /v2.0/networks?project_id={projid} HTTP/1.1\" status: 200  len: {len} time: {rtime}", 'gen load galera')
t('slow_response', 'WARNING', 'nova-api', 'nova.osapi_compute.wsgi.server', 'req', 0,
  "{cip} \"GET /v2.1/{projid}/servers/detail HTTP/1.1\" status: 200 len: {len} time: {rtime}", 'gen load galera')
t('slow_response', 'WARNING', 'nova-api', 'nova.osapi_compute.wsgi.server', 'req', 0,
  "{cip} \"GET /v2.1/os-hypervisors/detail HTTP/1.1\" status: 200 len: {len} time: {rtime}", 'gen load')
t('slow_response', 'WARNING', 'nova-api', 'nova.osapi_compute.wsgi.server', 'req', 0,
  "{cip} \"POST /v2.1/{projid}/servers HTTP/1.1\" status: 202 len: {len} time: {rtime}", 'gen load galera')
t('slow_response', 'WARNING', 'keystone', 'keystone.server.flask.request_processing.req_logging', 'sys', 0,
  "Slow request: GET /v3/auth/tokens took {rtime}s", 'gen load memcache')
t('slow_response', 'WARNING', 'keystone', 'keystone.server.flask.request_processing.req_logging', 'sys', 0,
  "Slow request: POST /v3/auth/tokens took {rtime}s", 'gen load memcache')
t('slow_response', 'WARNING', 'cinder-volume', 'oslo_service.loopingcall', 'none', 0,
  "Function 'cinder.service.Service.report_state' run outlasted interval by {secs} sec", 'gen ceph rebal')
t('slow_response', 'WARNING', 'cinder-api', 'cinder.api.openstack.wsgi', 'req', 0,
  "{cip} \"GET /v3/{projid}/volumes/detail HTTP/1.1\" status: 200 len: {len} time: {rtime}", 'gen load galera')
t('slow_response', 'WARNING', 'nova-conductor', 'oslo_service.loopingcall', 'none', 0,
  "Function 'nova.servicegroup.drivers.db.DbDriver._report_state' run outlasted interval by {secs} sec", 'gen galera regress')
t('slow_response', 'WARNING', 'nova-scheduler', 'nova.scheduler.manager', 'req', 0,
  "Scheduling took {secs}s for request {uuid}; placement returned {ncand} allocation candidates", 'gen load nvh')

# memory_pressure
t('memory_pressure', 'WARNING', 'nova-compute', 'nova.compute.resource_tracker', 'sys', 0,
  "Free memory on {host} is {mfree} MB ({mpct}% of {mtot} MB, reserved_host_memory_mb=16384); swap used {swap} MB", 'gen')
t('memory_pressure', 'WARNING', 'nova-compute', 'nova.virt.libvirt.driver', 'none', 1,
  "Guest memory balloon target not reached: target {btarget} KiB, actual {bactual} KiB", 'gen')
t('memory_pressure', 'WARNING', 'nova-compute', 'nova.virt.libvirt.host', 'none', 0,
  "Host {host} under memory pressure: ksmd sharing {ksm} pages, kswapd active, MemAvailable {mfree} MB", 'gen')
t('memory_pressure', 'WARNING', 'placement-api', 'placement.objects.allocation', 'req', 0,
  "Over capacity for MEMORY_MB on resource provider {rp}. Needed: {fmb}, Used: {mused}, Capacity: {mcap}.0", 'gen')

# connection_pool_warn
t('connection_pool_warn', 'WARNING', 'nova-api', 'urllib3.connectionpool', 'req', 0,
  "Connection pool is full, discarding connection: placement-int.cloud.internal. Connection pool size: 10", 'gen load galera')
t('connection_pool_warn', 'WARNING', 'nova-api', 'sqlalchemy.pool.impl.QueuePool', 'none', 0,
  "QueuePool overflow in use: {ovfuse}/{ovf} connections (pool_size={pool}, checked out {chk})", 'gen load galera')
t('connection_pool_warn', 'WARNING', 'nova-api', 'oslo.messaging._drivers.amqpdriver', 'none', 0,
  "Number of call queues is {ncq}, greater than warning threshold: {thq}. There could be a leak. Increasing threshold to: {nthq}", 'gen rabbit')
t('connection_pool_warn', 'WARNING', 'neutron-server', 'urllib3.connectionpool', 'req', 0,
  "Connection pool is full, discarding connection: nova-int.cloud.internal. Connection pool size: 10", 'gen load')
t('connection_pool_warn', 'WARNING', 'neutron-server', 'oslo_db.api', 'none', 0,
  "DB error, retrying: (pymysql.err.OperationalError) (1213, 'Deadlock found when trying to get lock; try restarting transaction')", 'gen load galera')
t('connection_pool_warn', 'WARNING', 'neutron-server', 'sqlalchemy.pool.impl.QueuePool', 'none', 0,
  "QueuePool overflow in use: {ovfuse}/{ovf} connections (pool_size={pool}, checked out {chk})", 'gen load galera')
t('connection_pool_warn', 'WARNING', 'keystone', 'sqlalchemy.pool.impl.QueuePool', 'none', 0,
  "QueuePool overflow in use: {ovfuse}/{ovf} connections (pool_size={pool}, checked out {chk})", 'gen load galera')
t('connection_pool_warn', 'WARNING', 'keystone', 'oslo_cache.core', 'none', 0,
  "Memcache client pool exhausted: {mcin}/{mcmax} connections in use, waiting for a free connection", 'gen load memcache')
t('connection_pool_warn', 'WARNING', 'cinder-api', 'urllib3.connectionpool', 'req', 0,
  "Connection pool is full, discarding connection: nova-int.cloud.internal. Connection pool size: 10", 'gen load')
t('connection_pool_warn', 'WARNING', 'nova-conductor', 'oslo.messaging._drivers.amqpdriver', 'none', 0,
  "Number of call queues is {ncq}, greater than warning threshold: {thq}. There could be a leak. Increasing threshold to: {nthq}", 'gen rabbit')
t('connection_pool_warn', 'WARNING', 'placement-api', 'sqlalchemy.pool.impl.QueuePool', 'none', 0,
  "QueuePool overflow in use: {ovfuse}/{ovf} connections (pool_size={pool}, checked out {chk})", 'gen load galera')

# scheduler_degradation
t('scheduler_degradation', 'WARNING', 'nova-scheduler', 'nova.scheduler.manager', 'req', 0,
  "Got no allocation candidates from the Placement API. This could be due to insufficient resources or a temporary occurrence "
  "as compute nodes start up.", 'gen nvh')
t('scheduler_degradation', 'WARNING', 'nova-scheduler', 'nova.filters', 'req', 0,
  "Filtering removed all hosts for the request with instance ID '{inst}'. Filter results: ['AvailabilityZoneFilter: (start: "
  "{nhost}, end: {nhost})', 'ComputeFilter: (start: {nhost}, end: {nhost2})', 'ComputeCapabilitiesFilter: (start: {nhost2}, end: "
  "{nhost2})', 'ImagePropertiesFilter: (start: {nhost2}, end: {nhost2})', 'ServerGroupAntiAffinityFilter: (start: {nhost2}, end: "
  "{nhost3})', 'ServerGroupAffinityFilter: (start: {nhost3}, end: 0)']", 'gen nvh')
t('scheduler_degradation', 'WARNING', 'nova-scheduler', 'nova.scheduler.manager', 'req', 0,
  "Only {ncand} allocation candidates returned for flavor {flavor} (requested {fvcpu} VCPU, {fmb} MB); weighed best host "
  "{host} has {free} MB free", 'gen nvh')
t('scheduler_degradation', 'WARNING', 'nova-conductor', 'nova.scheduler.utils', 'req', 1,
  "Rescheduling instance {inst} after build failure on {host}: attempt {attempt} of 3", 'gen nvh ovs libvirt hostdown')
t('scheduler_degradation', 'WARNING', 'nova-conductor', 'nova.scheduler.utils', 'req', 0,
  "Failed to compute_task_build_instances: No valid host was found. There are not enough hosts available.", 'nvh')

# quota_pressure
t('quota_pressure', 'WARNING', 'nova-api', 'nova.quota', 'req', 0,
  "Project {projid} is at {q_inst_p}% of its instances quota ({q_inst_u}/{q_inst_l})", 'quota')
t('quota_pressure', 'WARNING', 'nova-api', 'nova.quota', 'req', 0,
  "Project {projid} is at {q_inst_p}% of its cores quota ({q_cores_u}/{q_cores_l})", 'quota')
t('quota_pressure', 'WARNING', 'nova-api', 'nova.quota', 'req', 0,
  "Project {projid} is at {q_inst_p}% of its ram quota ({q_ram_u}/{q_ram_l} MB)", 'quota')
t('quota_pressure', 'WARNING', 'cinder-api', 'cinder.quota', 'req', 0,
  "Project {projid} is at {q_gb_p}% of its gigabytes quota ({q_gb_u}G/{q_gb_l}G)", 'quota')
t('quota_pressure', 'WARNING', 'neutron-server', 'neutron.quota', 'req', 0,
  "Project {projid} is at {q_port_p}% of its port quota ({q_port_u}/{q_port_l})", 'quota')

# disk_io_degradation
t('disk_io_degradation', 'WARNING', 'cinder-volume', 'cinder.volume.drivers.rbd', 'none', 0,
  "Ceph cluster {fsid} is HEALTH_WARN: {nslow} slow ops, oldest one blocked for {secs} sec, daemons [osd.{osd1},osd.{osd2}] have slow ops.", 'gen ceph rebal')
t('disk_io_degradation', 'WARNING', 'cinder-volume', 'cinder.volume.drivers.rbd', 'none', 0,
  "Ceph pool 'volumes' is at {cephpct}% of usable capacity (nearfull_ratio=0.85)", 'cephfull')
t('disk_io_degradation', 'WARNING', 'cinder-volume', 'cinder.volume.drivers.rbd', 'none', 0,
  "Ceph cluster {fsid} is HEALTH_WARN: Degraded data redundancy: {degobj}/{totobj} objects degraded ({degpct}%), {pgs} pgs degraded", 'ceph rebal')
t('disk_io_degradation', 'WARNING', 'cinder-volume', 'cinder.volume.drivers.rbd', 'none', 0,
  "Ceph cluster {fsid} is HEALTH_WARN: 1 osds down; osd.{osd1} ({stor}) is down", 'ceph')
t('disk_io_degradation', 'WARNING', 'cinder-backup', 'cinder.backup.drivers.ceph', 'req', 0,
  "Backup {bk} of volume {vol} is progressing slowly: {mbps} MB/s (expected >= 150 MB/s)", 'gen backup ceph rebal')
t('disk_io_degradation', 'WARNING', 'nova-compute', 'nova.virt.libvirt.driver', 'none', 1,
  "Disk vda latency high: avg write latency {lat_ms} ms over last 60s (rbd volumes/volume-{vol})", 'gen ceph rebal backup')
t('disk_io_degradation', 'WARNING', 'nova-compute', 'nova.virt.libvirt.imagebackend', 'req', 1,
  "RBD clone of image {img} for instance took {secs}s", 'gen ceph rebal')

# cascade_indicator
t('cascade_indicator', 'WARNING', 'nova-compute', 'nova.servicegroup.drivers.db', 'none', 0,
  "Lost connection to nova-conductor for reporting service status.", 'rabbit galera upgrade maint')
t('cascade_indicator', 'WARNING', 'nova-compute', 'oslo.messaging._drivers.impl_rabbit', 'none', 0, AMQP_RECOV, 'gen rabbit upgrade maint')
t('cascade_indicator', 'WARNING', 'nova-compute', 'nova.conductor.api', 'none', 0,
  "Timed out waiting for nova-conductor.  Is it running? Or did this service start before nova-conductor?  Reattempting "
  "establishment of nova-conductor connection...", 'rabbit upgrade')
t('cascade_indicator', 'WARNING', 'neutron-server', 'neutron.db.agents_db', 'none', 0,
  "Agent healthcheck: found {dead} dead agents out of {nagents}: Open vSwitch agent last heartbeat {hb} on {host}", 'gen rabbit ovs upgrade maint hostdown')
t('cascade_indicator', 'WARNING', 'neutron-openvswitch-agent', 'neutron.plugins.ml2.drivers.openvswitch.agent.ovs_neutron_agent', 'none', 0,
  "OVS is dead. OVSNeutronAgent will keep running and checking OVS status periodically.", 'ovs maint')
t('cascade_indicator', 'WARNING', 'neutron-openvswitch-agent', 'oslo.messaging._drivers.impl_rabbit', 'none', 0, AMQP_RECOV, 'gen rabbit upgrade maint')
t('cascade_indicator', 'WARNING', 'neutron-server', 'neutron.plugins.ml2.managers', 'req', 0,
  "Port {port} on network {net} not bound, no agent of type Open vSwitch agent registered on host {host}", 'ovs hostdown')
t('cascade_indicator', 'WARNING', 'neutron-l3-agent', 'neutron.agent.l3.ha', 'none', 0,
  "Router {router} transitioned to backup, VRRP master lost on {netnode}", 'l3')
t('cascade_indicator', 'WARNING', 'nova-scheduler', 'nova.servicegroup.drivers.db', 'none', 0,
  "Seems service nova-compute on host {host} is down. Last heartbeat was {hb}. Elapsed time is {elapsed}", 'gen hostdown maint libvirt upgrade')
t('cascade_indicator', 'WARNING', 'nova-conductor', 'oslo.messaging._drivers.impl_rabbit', 'none', 0, AMQP_RECOV, 'gen rabbit upgrade')
t('cascade_indicator', 'WARNING', 'cinder-scheduler', 'cinder.scheduler.host_manager', 'none', 0,
  "volume service is down. (host: {ctl}@rbd-ceph)", 'rabbit ceph upgrade')
t('cascade_indicator', 'WARNING', 'cinder-volume', 'oslo.messaging._drivers.impl_rabbit', 'none', 0, AMQP_RECOV, 'gen rabbit upgrade')
t('cascade_indicator', 'WARNING', 'nova-api', 'oslo.messaging._drivers.impl_rabbit', 'none', 0, AMQP_RECOV, 'rabbit upgrade')
t('cascade_indicator', 'WARNING', 'nova-api', 'nova.api.openstack.compute.services', 'req', 0,
  "Compute service nova-compute on host {host} reported down; instances on it are unreachable", 'hostdown')
t('cascade_indicator', 'WARNING', 'keystone', 'oslo_cache.core', 'none', 0,
  "Marking memcached server {ctlip}:11211 dead for 30 seconds", 'memcache')
t('cascade_indicator', 'WARNING', 'keystone', 'oslo.messaging._drivers.impl_rabbit', 'none', 0, AMQP_RECOV, 'rabbit upgrade')

TEMPLATES = T
