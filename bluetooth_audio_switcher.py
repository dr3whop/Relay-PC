"""Windows audio defaults and paired Bluetooth health.

Run with "status" for JSON and "switch ENDPOINT_ID" for the standard playback
default. Use --direction capture for microphones and --role communications or
--role all for communications defaults. Run as the interactive user on Windows
with Windows PowerShell 5.1. Switches use the undocumented PolicyConfig COM
interface and fail explicitly on Windows versions where it is unavailable.
Windows must expose Bluetooth audio classification or an associated audio endpoint
for the device to appear in the Bluetooth inventory.
"""

import argparse
import json
import os
import re
import subprocess
import sys


_DIRECTIONS = {"playback": 0, "capture": 1}
_ROLES = {"default": "0,1", "communications": "2", "all": "0,1,2"}


class AudioError(RuntimeError):
    """Windows could not read or verify the requested audio operation."""


_ADAPTER = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

namespace RelayAudio {
    [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
    class DeviceEnumerator {}

    [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"),
     InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IDeviceEnumerator {
        void EnumAudioEndpoints(int direction, uint mask, out IDeviceCollection devices);
        [PreserveSig] int GetDefaultAudioEndpoint(int direction, int role, out IDevice device);
    }

    [ComImport, Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"),
     InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IDeviceCollection {
        void GetCount(out uint count);
        void Item(uint index, out IDevice device);
    }

    [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"),
     InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IDevice {
        void Activate();
        void OpenPropertyStore();
        void GetId([MarshalAs(UnmanagedType.LPWStr)] out string id);
        void GetState(out uint state);
    }

    [ComImport, Guid("870AF99C-171D-4F9E-AF0D-E63DF40C2BC9")]
    class PolicyConfig {}

    // Unused methods preserve COM vtable order.
    [ComImport, Guid("F8679F50-850A-41CF-9C72-430F290290C8"),
     InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IPolicyConfig {
        void GetMixFormat();
        void GetDeviceFormat();
        void ResetDeviceFormat();
        void SetDeviceFormat();
        void GetProcessingPeriod();
        void SetProcessingPeriod();
        void GetShareMode();
        void SetShareMode();
        void GetPropertyValue();
        void SetPropertyValue();
        void SetDefaultEndpoint([MarshalAs(UnmanagedType.LPWStr)] string id, int role);
    }

    public sealed class Endpoint {
        public string Id { get; set; }
        public uint State { get; set; }
    }

    public sealed class Audio {
        private readonly IDeviceEnumerator devices = (IDeviceEnumerator)new DeviceEnumerator();

        public Endpoint[] List(int direction) {
            IDeviceCollection collection;
            devices.EnumAudioEndpoints(direction, 15, out collection);
            var endpoints = new List<Endpoint>();
            uint count;
            collection.GetCount(out count);
            for (uint index = 0; index < count; index++) {
                IDevice device;
                collection.Item(index, out device);
                string id;
                uint state;
                device.GetId(out id);
                device.GetState(out state);
                endpoints.Add(new Endpoint { Id = id, State = state });
            }
            return endpoints.ToArray();
        }

        public string Default(int direction, int role) {
            IDevice device;
            int result = devices.GetDefaultAudioEndpoint(direction, role, out device);
            if (result == unchecked((int)0x80070490)) return null;
            Marshal.ThrowExceptionForHR(result);
            string id;
            device.GetId(out id);
            return id;
        }

        public void Switch(string id, int direction, int[] roles) {
            var target = Array.Find(List(direction), endpoint => endpoint.Id == id);
            if (target == null || target.State != 1)
                throw new InvalidOperationException("Select an active endpoint in the requested direction.");

            var previous = Array.ConvertAll(roles, role => Default(direction, role));
            if (Array.IndexOf(previous, null) >= 0)
                throw new InvalidOperationException("Windows did not report restorable defaults.");
            var policy = (IPolicyConfig)new PolicyConfig();
            try {
                for (int index = 0; index < roles.Length; index++) {
                    if (previous[index] != id)
                        policy.SetDefaultEndpoint(id, roles[index]);
                }
                foreach (int role in roles) {
                    if (Default(direction, role) != id)
                        throw new InvalidOperationException("Windows did not confirm the new default.");
                }
            } catch (Exception failure) {
                bool couldRestore = true;
                for (int index = 0; index < roles.Length; index++) {
                    try {
                        if (previous[index] != id && Default(direction, roles[index]) == id) {
                            policy.SetDefaultEndpoint(previous[index], roles[index]);
                            couldRestore &= Default(direction, roles[index]) == previous[index];
                        }
                    } catch (Exception) {
                        couldRestore = false;
                    }
                }
                if (!couldRestore)
                    throw new InvalidOperationException(
                        failure.Message + " Audio defaults could not be fully restored.", failure);
                throw;
            }
        }
    }
}
'@
$audio = New-Object RelayAudio.Audio
"""

_STATUS = r"""
$pnp = @{}
foreach ($device in Get-PnpDevice -Class AudioEndpoint -ErrorAction SilentlyContinue) {
    $pnp[$device.InstanceId] = $device.FriendlyName
}
$containers = @{}
if ($pnp.Count -gt 0) {
    $properties = Get-PnpDeviceProperty -InstanceId @($pnp.Keys) -KeyName DEVPKEY_Device_ContainerId -ErrorAction SilentlyContinue
    foreach ($property in $properties) {
        if ($property.Data) { $containers[$property.InstanceId] = [guid]$property.Data }
    }
}
$states = @{1='active'; 2='disabled'; 4='not_present'; 8='unplugged'}
$roleNames = @('console', 'multimedia', 'communications')
$directions = @('playback', 'capture')
$endpoints = @(for ($flow = 0; $flow -lt $directions.Count; $flow++) {
    $defaults = @{}
    foreach ($role in 0..2) { $defaults[$role] = $audio.Default($flow, $role) }
    foreach ($endpoint in $audio.List($flow)) {
        $instance = 'SWD\MMDEVAPI\' + $endpoint.Id
        $name = $pnp[$instance]
        if (-not $name) { $name = $endpoint.Id }
        $state = $states[[int]$endpoint.State]
        if (-not $state) { $state = 'unknown' }
        $roles = @(0..2 | Where-Object { $defaults[$_] -eq $endpoint.Id } |
            ForEach-Object { $roleNames[$_] })
        [pscustomobject]@{
            id=$endpoint.Id; name=$name; state=$state; direction=$directions[$flow]
            default_roles=$roles; container_id=$containers[$instance]
        }
    }
})

function Get-PairedBluetooth {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $null = [Windows.Devices.Enumeration.DeviceInformation,Windows.Devices.Enumeration,ContentType=WindowsRuntime]
    $null = [Windows.Devices.Enumeration.DeviceInformationCollection,Windows.Devices.Enumeration,ContentType=WindowsRuntime]
    $null = [Windows.Devices.Bluetooth.BluetoothDevice,Windows.Devices.Bluetooth,ContentType=WindowsRuntime]
    $null = [Windows.Devices.Bluetooth.BluetoothLEDevice,Windows.Devices.Bluetooth,ContentType=WindowsRuntime]
    $asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and
        $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -like 'IAsyncOperation?1'
    }
    $asTask = $asTask.MakeGenericMethod([Windows.Devices.Enumeration.DeviceInformationCollection])
    $connected = 'System.Devices.Aep.IsConnected'
    $container = 'System.Devices.Aep.ContainerId'
    $major = 'System.Devices.Aep.Bluetooth.Cod.Major'
    $audioService = 'System.Devices.Aep.Bluetooth.Cod.Services.Audio'
    $category = 'System.Devices.Aep.Category'
    $properties = [string[]]@($connected, $container, $major, $audioService, $category)
    $classic = [Windows.Devices.Bluetooth.BluetoothDevice]::GetDeviceSelectorFromPairingState($true)
    $lowEnergy = [Windows.Devices.Bluetooth.BluetoothLEDevice]::GetDeviceSelectorFromPairingState($true)
    $operation = [Windows.Devices.Enumeration.DeviceInformation]::FindAllAsync(
        "($classic) OR ($lowEnergy)", $properties, 'AssociationEndpoint')
    $task = $asTask.Invoke($null, @($operation))
    foreach ($device in $task.GetAwaiter().GetResult()) {
        $props = $device.Properties
        $group = $props[$container]
        $related = @()
        if ($group -and $group -ne [guid]::Empty) {
            $related = @($endpoints | Where-Object { $_.container_id -eq $group })
        }
        if ($related.Count -eq 0 -and $props[$major] -ne 4 -and
            $props[$audioService] -ne $true -and
            -not ($props[$category] -match '^(Audio|Multimedia\.Audio)(\.|$)')) {
            continue
        }
        $connection = 'unknown'
        if ($props[$connected] -eq $true) { $connection = 'connected' }
        if ($props[$connected] -eq $false) { $connection = 'disconnected' }
        [pscustomobject]@{
            id=$device.Id; name=$device.Name; connection=$connection
            endpoint_ids=@($related | ForEach-Object { $_.id })
        }
    }
}
$bluetoothError = $null
try {
    $bluetooth = @(Get-PairedBluetooth)
} catch {
    $bluetooth = @()
    $bluetoothError = $_.Exception.Message
}
@{endpoints=$endpoints; bluetooth=$bluetooth; bluetooth_error=$bluetoothError} |
    ConvertTo-Json -Depth 5 -Compress
"""

_SWITCH = r"""
$mutex = New-Object System.Threading.Mutex($false, 'Local\Relay.AudioDefaults')
$acquired = $false
try {
    try { $acquired = $mutex.WaitOne(5000) }
    catch [System.Threading.AbandonedMutexException] { $acquired = $true }
    if (-not $acquired) { throw 'Another Relay audio switch is in progress.' }
    $roles = [int[]]($env:RELAY_AUDIO_ROLES.Split(','))
    $audio.Switch($env:RELAY_AUDIO_ENDPOINT, [int]$env:RELAY_AUDIO_DIRECTION, $roles)
    @{verified=$true} | ConvertTo-Json -Compress
} finally {
    if ($acquired) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
"""


def _powershell(script: str, arguments: dict[str, str] | None = None) -> dict:
    if sys.platform != "win32":
        raise AudioError("Windows audio management requires Windows.")
    executable = os.path.join(
        os.environ.get("SystemRoot", r"C:\Windows"),
        r"System32\WindowsPowerShell\v1.0\powershell.exe",
    )
    # Endpoint IDs travel as environment data and are never evaluated as script.
    try:
        result = subprocess.run(
            [executable, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _ADAPTER + script],
            env={**os.environ, **(arguments or {})},
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=True,
        )
        payload = json.loads(result.stdout)
    except subprocess.CalledProcessError as error:
        detail = (error.stderr or "").removeprefix("#< CLIXML")
        detail = " ".join(re.sub(r"<[^>]+>|_x000D__x000A_", " ", detail).split())
        raise AudioError(detail[:400] or "Windows PowerShell failed.") from error
    except subprocess.TimeoutExpired as error:
        raise AudioError("Windows audio operation timed out. Check current defaults before retrying.") from error
    except (OSError, ValueError) as error:
        raise AudioError("Could not run Windows PowerShell or decode its response.") from error
    if not isinstance(payload, dict):
        raise AudioError("Windows PowerShell returned an unexpected response.")
    return payload


def audio_status() -> dict:
    """Return endpoints, default roles, paired Bluetooth links and any Bluetooth error."""
    status = _powershell(_STATUS)
    if not isinstance(status.get("endpoints"), list) or not isinstance(status.get("bluetooth"), list):
        raise AudioError("Windows PowerShell returned an incomplete audio inventory.")
    return status


def switch_default_device(
    endpoint_id: str, *, direction: str = "playback", role: str = "default"
) -> None:
    """Set and verify the requested roles. Raise AudioError on Windows failure."""
    if not endpoint_id or any(ord(character) < 32 for character in endpoint_id):
        raise ValueError("A valid endpoint ID is required.")
    if direction not in _DIRECTIONS or role not in _ROLES:
        raise ValueError("Invalid audio direction or role.")
    result = _powershell(_SWITCH, {
        "RELAY_AUDIO_ENDPOINT": endpoint_id,
        "RELAY_AUDIO_DIRECTION": str(_DIRECTIONS[direction]),
        "RELAY_AUDIO_ROLES": _ROLES[role],
    })
    if result.get("verified") is not True:
        raise AudioError("Windows did not verify the default audio switch.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="Show endpoint and Bluetooth health as JSON")
    switch = commands.add_parser("switch", help="Change the default audio endpoint")
    switch.add_argument("endpoint_id")
    switch.add_argument("--direction", choices=_DIRECTIONS, default="playback")
    switch.add_argument("--role", choices=_ROLES, default="default")
    args = parser.parse_args()
    try:
        if args.command == "status":
            print(json.dumps(audio_status(), indent=2))
        else:
            switch_default_device(args.endpoint_id, direction=args.direction, role=args.role)
            print("Windows verified the default audio endpoint.")
    except (AudioError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
