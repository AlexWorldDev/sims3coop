using System;
using System.Collections.Generic;
using System.Text;
using Sims3.Gameplay.Abstracts;
using Sims3.SimIFace;

namespace Sims3Coop
{
    public static partial class Coop
    {
        private sealed class VisualCall
        {
            public string Domain, Method;
            public object[] Args;
            public object Result;
        }
        private sealed class DriverImage
        {
            public VisualCall Acquire;
            public readonly SortedDictionary<uint, VisualCall> Actors = new SortedDictionary<uint, VisualCall>();
            public readonly SortedDictionary<string, VisualCall> Parameters = new SortedDictionary<string, VisualCall>();
            public readonly SortedDictionary<uint, VisualCall> States = new SortedDictionary<uint, VisualCall>();
        }
        private static readonly SortedDictionary<uint, DriverImage> DriverImages = new SortedDictionary<uint, DriverImage>();
        private static readonly SortedDictionary<string, VisualCall> DirectImages = new SortedDictionary<string, VisualCall>();
        private static readonly Dictionary<ulong, GameObject> ReplayAnimatedObjects = new Dictionary<ulong, GameObject>();

        public static void PreparePresentation(object sender, EventArgs e) { InstallBoundaries(); }
        public static void ForgetPresentation(object sender, EventArgs e)
        {
            DriverImages.Clear(); DirectImages.Clear(); VisualTape.Clear(); sVisualSequence = 0;
            ReplayDrivers.Clear(); ReplayAnimatedObjects.Clear();
        }

        private static VisualCall Call(string domain, string method, object[] args, object result)
        {
            VisualCall value = new VisualCall(); value.Domain = domain; value.Method = method;
            value.Args = (object[])args.Clone(); value.Result = result; return value;
        }

        private static void ObservePresentation(string domain, string method, object[] args, object result, bool after)
        {
            if (sNativeRole == "guest" || sApplyDepth != 0) return;
            try
            {
                string name = MethodName(method);
                if (domain == "SacsProxy")
                {
                    if (name == "AcquireDriver" && after)
                    {
                        uint id = Convert.ToUInt32(result, Inv);
                        if (id == 0) return;
                        if (DriverImages.Count >= 512 && !DriverImages.ContainsKey(id)) throw new InvalidOperationException("Active state machine limit exceeded");
                        DriverImage image = new DriverImage(); image.Acquire = Call(domain, method, args, result); DriverImages[id] = image;
                        return;
                    }
                    if (after || args.Length == 0) return;
                    if (!Contains(new string[] { "ReleaseDriver", "SetActor", "SetParam", "EnterState", "RequestState" }, name)) return;
                    uint handle = Convert.ToUInt32(args[name == "RequestState" ? 1 : 0], Inv);
                    if (name == "ReleaseDriver") { DriverImages.Remove(handle); return; }
                    DriverImage current;
                    if (!DriverImages.TryGetValue(handle, out current)) return;
                    if (name == "SetActor") current.Actors[(uint)args[1]] = Call(domain, method, args, null);
                    else if (name == "SetParam")
                    {
                        StringBuilder key = new StringBuilder(method);
                        for (int i = 1; i < args.Length - 1; i++) key.Append(':').Append(B64(Convert.ToString(args[i], Inv)));
                        if (current.Parameters.Count >= 256 && !current.Parameters.ContainsKey(key.ToString())) throw new InvalidOperationException("State machine parameter limit exceeded");
                        current.Parameters[key.ToString()] = Call(domain, method, args, null);
                    }
                    else if (name == "EnterState" || name == "RequestState")
                    {
                        uint actor = (uint)args[name == "RequestState" ? 2 : 1], state = (uint)args[name == "RequestState" ? 3 : 2];
                        current.States[actor] = Call(domain, "EnterState(System.UInt32,System.UInt32,System.UInt32)", new object[] { handle, actor, state }, null);
                    }
                }
                else if (domain == "AnimationProxy" && !after && args.Length > 0 && args[0] is ObjectGuid && Contains(AnimationWrites, name))
                {
                    ulong id = ((ObjectGuid)args[0]).Value;
                    if (name == "StopAllAnimation")
                    {
                        List<string> remove = new List<string>();
                        foreach (string key in DirectImages.Keys) if (key.StartsWith(id.ToString(Inv) + ":")) remove.Add(key);
                        foreach (string key in remove) DirectImages.Remove(key);
                        return;
                    }
                    string suffix = name;
                    if (name == "PlayAnimation" || name == "StartPose") suffix = "track:" + Convert.ToString(args[1], Inv);
                    else if (name == "SetBonePosition" || name == "SetBoneTimeRotation") suffix += ":" + Convert.ToString(args[1], Inv);
                    string entry = id.ToString(Inv) + ":" + suffix;
                    if (DirectImages.Count >= 4096 && !DirectImages.ContainsKey(entry)) throw new InvalidOperationException("Direct animation baseline limit exceeded");
                    DirectImages[entry] = Call(domain, method, args, null);
                }
            }
            catch (Exception ex) { sVisualFault = "Presentation baseline failed: " + ex.Message; }
        }

        private static string EncodeCall(long sequence, VisualCall call)
        {
            StringBuilder line = new StringBuilder(sequence.ToString(Inv));
            line.Append('\t').Append(call.Domain).Append('\t').Append(B64(call.Method)).Append('\t').Append(B64(EncodeVisual(call.Result)));
            foreach (object value in call.Args) line.Append('\t').Append(B64(EncodeVisual(value)));
            return line.ToString();
        }

        private static void CapturePresentation(StringBuilder output)
        {
            long floor = VisualTape.Count == 0 ? sVisualSequence : long.Parse(VisualTape[0].Split('\t')[0], Inv) - 1;
            output.Append("W\t").Append(floor.ToString(Inv)).Append('\t').Append(sVisualSequence.ToString(Inv)).Append('\n');
            long sequence = 0;
            List<uint> deadDrivers = new List<uint>();
            foreach (KeyValuePair<uint, DriverImage> pair in DriverImages)
            {
                DriverImage image = pair.Value;
                GameObject host = ((ObjectGuid)image.Acquire.Args[1]).ObjectFromId<GameObject>();
                if (host == null || host.HasBeenDestroyed) { deadDrivers.Add(pair.Key); continue; }
                int start = output.Length;
                long previous = sequence;
                try
                {
                    output.Append("B\t").Append(EncodeCall(++sequence, image.Acquire)).Append('\n');
                    foreach (VisualCall actor in image.Actors.Values) output.Append("B\t").Append(EncodeCall(++sequence, actor)).Append('\n');
                    foreach (VisualCall param in image.Parameters.Values) output.Append("B\t").Append(EncodeCall(++sequence, param)).Append('\n');
                    foreach (VisualCall state in image.States.Values) output.Append("B\t").Append(EncodeCall(++sequence, state)).Append('\n');
                }
                catch (MissingVisualBinding)
                {
                    // Do not publish a machine without all its actors. It may
                    // become valid again after the next SetActor callback.
                    output.Length = start;
                    sequence = previous;
                }
            }
            foreach (uint driver in deadDrivers) DriverImages.Remove(driver);
            List<string> deadDirect = new List<string>();
            foreach (KeyValuePair<string, VisualCall> pair in DirectImages)
            {
                VisualCall direct = pair.Value;
                GameObject target = ((ObjectGuid)direct.Args[0]).ObjectFromId<GameObject>();
                if (target != null && !target.HasBeenDestroyed) output.Append("B\t").Append(EncodeCall(++sequence, direct)).Append('\n');
                else deadDirect.Add(pair.Key);
            }
            foreach (string key in deadDirect) DirectImages.Remove(key);
            foreach (string line in VisualTape) output.Append("V\t").Append(line).Append('\n');
        }

        private static void ResetReplayPresentation()
        {
            System.Reflection.FieldInfo field = BoundaryField("SacsProxy");
            object receiver = field == null ? null : field.GetValue(null);
            Type contract = typeof(ObjectGuid).Assembly.GetType("Sims3.SimIFace.ISacsProxy");
            if (receiver != null) foreach (uint driver in ReplayDrivers.Values)
                contract.GetMethod("ReleaseDriver").Invoke(receiver, new object[] { driver });
            ReplayDrivers.Clear();
            field = BoundaryField("AnimationProxy"); receiver = field == null ? null : field.GetValue(null);
            contract = typeof(ObjectGuid).Assembly.GetType("Sims3.SimIFace.IAnimation");
            if (receiver != null) foreach (GameObject obj in ReplayAnimatedObjects.Values)
                if (obj != null && !obj.HasBeenDestroyed) contract.GetMethod("StopAllAnimation").Invoke(receiver, new object[] { obj.ObjectId });
            ReplayAnimatedObjects.Clear(); sVisualApplied = 0;
        }
    }
}
