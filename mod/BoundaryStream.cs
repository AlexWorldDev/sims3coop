using System;
using System.Collections;
using System.Collections.Generic;
using System.Reflection;
using System.Text;
using Sims3.Gameplay.Abstracts;
using Sims3.SimIFace;

namespace Sims3Coop
{
    public static partial class Coop
    {
        private static readonly List<string> VisualTape = new List<string>();
        private static readonly Dictionary<uint, uint> ReplayDrivers = new Dictionary<uint, uint>();
        private static long sVisualSequence, sVisualApplied;
        private static string sVisualFault;
        // A prop may be disposed between a native callback and the next
        // snapshot. It has no valid peer. Never send its raw runtime ID.
        private sealed class MissingVisualBinding : Exception { }
        private static readonly string[] SacsWrites = new string[] { "ReleaseDriver", "SetActor", "SetParam", "EnterState", "RequestState", "Interrupt", "Pause", "Continue", "StopAllAnimation", "SetRig", "SetClipInterruptible" };
        private static readonly string[] AnimationWrites = new string[] { "SetBonePosition", "SetBoneTimeRotation", "CreateTransformController", "CreateTimeController", "PlayAnimation", "StartPose", "StopAllAnimation", "ForceAnimation", "PlayProcedurallyMotionAccumulatedAnimation", "EnableDisableForceDiscontinuousOnParenting", "EnableDisableLargeAnimalEvalNode", "EnableDisableScubaDivingMode", "SetLookAtsHidden" };

        private static bool Contains(string[] values, string value) { foreach (string item in values) if (item == value) return true; return false; }
        private static string MethodName(string signature) { return signature.Substring(0, signature.IndexOf('(')); }

        private static FieldInfo BoundaryField(string domain)
        {
            Type type = typeof(ObjectGuid).Assembly.GetType(domain == "SacsProxy" ? "Sims3.SimIFace.SacsProxy" : "Sims3.SimIFace.Animation", false);
            return type == null ? null : type.GetField(domain == "SacsProxy" ? "gSacsProxy" : "Instance", BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public);
        }

        private static bool InstallBoundaries()
        {
            foreach (string domain in new string[] { "SacsProxy", "AnimationProxy" })
            {
                FieldInfo field = BoundaryField(domain);
                Type wrapper = typeof(Coop).Assembly.GetType("Sims3Coop.Generated." + domain, false);
                if (field == null || wrapper == null || field.GetValue(null) == null) return false;
                object current = field.GetValue(null);
                if (!wrapper.IsInstanceOfType(current)) field.SetValue(null, Activator.CreateInstance(wrapper, new object[] { current }));
            }
            return true;
        }

        public static void BoundaryBefore(string domain, string method, object[] arguments)
        {
            if (!sWorldLoaded) return;
            ObservePresentation(domain, method, arguments, null, false);
            if (sNativeRole != "host" || sApplyDepth != 0) return;
            string name = MethodName(method);
            if (!Contains(domain == "SacsProxy" ? SacsWrites : AnimationWrites, name)) return;
            RecordBoundary(domain, method, arguments, null);
        }

        public static void BoundaryAfter(string domain, string method, object[] arguments, object result)
        {
            if (!sWorldLoaded) return;
            ObservePresentation(domain, method, arguments, result, true);
            if (sNativeRole == "host" && sApplyDepth == 0 && domain == "SacsProxy" && MethodName(method) == "AcquireDriver")
                RecordBoundary(domain, method, arguments, result);
        }

        private static void RecordBoundary(string domain, string method, object[] arguments, object result)
        {
            // Recording must never throw into a running game interaction.
            try
            {
                if (VisualTape.Count >= 2048) VisualTape.RemoveRange(0, 1024);
                StringBuilder line = new StringBuilder();
                line.Append((++sVisualSequence).ToString(Inv)).Append('\t').Append(domain).Append('\t').Append(B64(method)).Append('\t').Append(B64(EncodeVisual(result)));
                foreach (object value in arguments) line.Append('\t').Append(B64(EncodeVisual(value)));
                VisualTape.Add(line.ToString());
            }
            catch (MissingVisualBinding)
            {
                // Sequence already advanced. Leave a gap below the next
                // window so guests restore the current live baseline once.
                VisualTape.Clear();
            }
            catch (Exception ex) { sVisualFault = "Unsupported presentation value in " + method + ": " + ex.Message; }
        }

        private static string EncodeVisual(object value)
        {
            if (value == null) return "n:";
            if (value is ObjectGuid)
            {
                ObjectGuid guid = (ObjectGuid)value;
                if (guid.Value == 0) return "g:0";
                GameObject obj = guid.ObjectFromId<GameObject>();
                if (obj == null || obj.HasBeenDestroyed) throw new MissingVisualBinding();
                return "g:" + NativeObjectId(obj);
            }
            if (value is ResourceKey)
            {
                ResourceKey key = (ResourceKey)value;
                return "r:" + key.InstanceId.ToString(Inv) + "," + key.TypeId.ToString(Inv) + "," + key.GroupId.ToString(Inv);
            }
            if (value is Vector3) { Vector3 v = (Vector3)value; return "v:" + F(v.x) + "," + F(v.y) + "," + F(v.z); }
            if (value is string) return "s:" + B64((string)value);
            if (value is bool) return (bool)value ? "b:1" : "b:0";
            if (value.GetType().IsEnum) return "e:" + Convert.ToInt64(value, Inv).ToString(Inv);
            if (value is byte || value is short || value is ushort || value is int || value is uint || value is long || value is ulong || value is float || value is double)
                return "d:" + Convert.ToString(value, Inv);
            throw new InvalidOperationException("Unsupported visual argument type " + value.GetType().FullName);
        }

        private static object DecodeVisual(string token, Type expected)
        {
            string value = token.Substring(2);
            if (token.StartsWith("n:")) return null;
            if (token.StartsWith("g:"))
            {
                if (value == "0") return new ObjectGuid(0);
                try { return NativeTarget(value).ObjectId; }
                catch (InvalidOperationException) { throw new MissingVisualBinding(); }
            }
            if (token.StartsWith("r:")) { string[] p = value.Split(','); return new ResourceKey(ulong.Parse(p[0], Inv), uint.Parse(p[1], Inv), uint.Parse(p[2], Inv)); }
            if (token.StartsWith("v:")) return NativeVector(value.Split(','), 0);
            if (token.StartsWith("s:")) return Encoding.UTF8.GetString(Convert.FromBase64String(value));
            if (token.StartsWith("b:")) return value == "1";
            if (token.StartsWith("e:")) return Enum.ToObject(expected, long.Parse(value, Inv));
            if (token.StartsWith("d:")) return Convert.ChangeType(value, expected, Inv);
            throw new InvalidOperationException("Unknown visual token");
        }

        private static string VisualSignature(MethodInfo method)
        {
            StringBuilder name = new StringBuilder(method.Name); name.Append('(');
            ParameterInfo[] p = method.GetParameters();
            for (int i = 0; i < p.Length; i++) { if (i != 0) name.Append(','); name.Append(p[i].ParameterType.FullName); }
            return name.Append(')').ToString();
        }

        private static void ApplyVisual(string[] fields)
        {
            long sequence = long.Parse(fields[1], Inv);
            if (sequence <= sVisualApplied) return;
            if (sequence != sVisualApplied + 1) throw new InvalidOperationException("Presentation sequence gap");
            string domain = fields[2];
            if (domain != "SacsProxy" && domain != "AnimationProxy") throw new InvalidOperationException("Unknown presentation domain");
            string signature = Encoding.UTF8.GetString(Convert.FromBase64String(fields[3]));
            string name = MethodName(signature);
            if (name != "AcquireDriver" && !Contains(domain == "SacsProxy" ? SacsWrites : AnimationWrites, name)) throw new InvalidOperationException("Presentation operation not allowed");
            FieldInfo field = BoundaryField(domain);
            object receiver = field == null ? null : field.GetValue(null);
            if (receiver == null) throw new InvalidOperationException("Native presentation interface unavailable");
            Type contract = typeof(ObjectGuid).Assembly.GetType(domain == "SacsProxy" ? "Sims3.SimIFace.ISacsProxy" : "Sims3.SimIFace.IAnimation");
            MethodInfo selected = null;
            foreach (MethodInfo method in contract.GetMethods()) if (VisualSignature(method) == signature) { selected = method; break; }
            if (selected == null) throw new InvalidOperationException("Native presentation signature mismatch");
            ParameterInfo[] parameters = selected.GetParameters();
            if (fields.Length != parameters.Length + 5) throw new InvalidOperationException("Visual argument count mismatch");
            object[] args = new object[parameters.Length];
            for (int i = 0; i < args.Length; i++) args[i] = DecodeVisual(Encoding.UTF8.GetString(Convert.FromBase64String(fields[i + 5])), parameters[i].ParameterType);
            if (domain == "SacsProxy" && name != "AcquireDriver" && args.Length > 0 && parameters[0].ParameterType == typeof(uint))
                args[0] = ReplayDriver((uint)args[0]);
            if (domain == "SacsProxy" && name == "RequestState")
            {
                args[0] = false; args[1] = ReplayDriver((uint)args[1]);
                if ((uint)args[7] != 0) args[7] = ReplayDriver((uint)args[7]);
            }
            if (domain == "SacsProxy" && name == "AcquireDriver") args[0] = false;
            uint released = domain == "SacsProxy" && name == "ReleaseDriver" ? uint.Parse(Encoding.UTF8.GetString(Convert.FromBase64String(fields[5])).Substring(2), Inv) : 0;
            object result = selected.Invoke(receiver, args);
            if (released != 0) ReplayDrivers.Remove(released);
            if (domain == "AnimationProxy" && args.Length > 0 && args[0] is ObjectGuid)
            {
                ObjectGuid id = (ObjectGuid)args[0]; GameObject obj = id.ObjectFromId<GameObject>();
                if (name == "StopAllAnimation") ReplayAnimatedObjects.Remove(id.Value);
                else if (obj != null) ReplayAnimatedObjects[id.Value] = obj;
            }
            if (domain == "SacsProxy" && name == "RequestState" && result != null && result.GetType().IsEnum && result.ToString() != "kSuccess")
                throw new InvalidOperationException("Native state transition refused: " + result.ToString());
            if (domain == "SacsProxy" && name == "AcquireDriver")
            {
                uint host = uint.Parse(Encoding.UTF8.GetString(Convert.FromBase64String(fields[4])).Substring(2), Inv);
                if (host == 0 || Convert.ToUInt32(result, Inv) == 0) throw new InvalidOperationException("State machine acquisition failed");
                ReplayDrivers[host] = Convert.ToUInt32(result, Inv);
            }
            sVisualApplied = sequence;
        }

        private static uint ReplayDriver(uint host)
        {
            uint result;
            if (!ReplayDrivers.TryGetValue(host, out result)) throw new MissingVisualBinding();
            return result;
        }
    }
}
