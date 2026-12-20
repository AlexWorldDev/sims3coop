using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text;
using Sims3.Gameplay;
using Sims3.Gameplay.Abstracts;
using Sims3.Gameplay.Actors;
using Sims3.Gameplay.CAS;
using Sims3.Gameplay.Utilities;
using Sims3.SimIFace;

namespace Sims3Coop
{
    public static partial class Coop
    {
        private static readonly string[] ScalarProperties = new string[] { "Charred", "IsBroken", "IsDirty", "IsOn", "IsOpen", "IsRunning" };
        private static readonly Dictionary<string, bool> MirrorManaged = new Dictionary<string, bool>();
        private static StringBuilder sMirrorBuffer;
        private static string sMirrorEpoch;
        private static long sMirrorRevision, sPendingRevision;
        private static bool sPresentationReady;
        private static bool sObjectDelta;
        private static readonly Dictionary<Type, Dictionary<string, PropertyInfo>> ScalarCache =
            new Dictionary<Type, Dictionary<string, PropertyInfo>>();

        private static PropertyInfo ScalarProperty(GameObject obj, string name)
        {
            if (!Contains(ScalarProperties, name)) return null;
            Type type = obj.GetType();
            Dictionary<string, PropertyInfo> properties;
            if (!ScalarCache.TryGetValue(type, out properties))
            {
                properties = new Dictionary<string, PropertyInfo>();
                ScalarCache.Add(type, properties);
            }
            PropertyInfo property;
            if (properties.TryGetValue(name, out property)) return property;
            property = type.GetProperty(name, BindingFlags.Instance | BindingFlags.Public);
            properties[name] = property != null && property.GetIndexParameters().Length == 0 && property.CanRead && property.CanWrite &&
                (property.PropertyType == typeof(bool) || property.PropertyType == typeof(int) || property.PropertyType == typeof(float)) ? property : null;
            return properties[name];
        }

        private static readonly Dictionary<Type, PropertyInfo[]> CaptureProperties = new Dictionary<Type, PropertyInfo[]>();
        private static readonly string TrueScalar = B64("b:1"), FalseScalar = B64("b:0");

        private static void CaptureObjectScalars(StringBuilder output, GameObject obj)
        {
            // Resolve the whitelist once per concrete type. Still sample live
            // values every frame, including those changed by the simulator.
            PropertyInfo[] properties;
            Type type = obj.GetType();
            if (!CaptureProperties.TryGetValue(type, out properties))
            {
                List<PropertyInfo> found = new List<PropertyInfo>();
                foreach (string name in ScalarProperties)
                {
                    PropertyInfo property = ScalarProperty(obj, name);
                    if (property != null) found.Add(property);
                }
                properties = found.ToArray();
                CaptureProperties.Add(type, properties);
            }
            foreach (PropertyInfo property in properties)
            {
                object value = property.GetValue(obj, null);
                string encoded = value is bool ? ((bool)value ? TrueScalar : FalseScalar) : B64(EncodeVisual(value));
                output.Append("P\t").Append(NativeObjectId(obj)).Append('\t').Append(property.Name).Append('\t')
                    .Append(encoded).Append('\n');
            }
        }

        // Stage both directions before changing any aliases. A permutation of
        // runtime IDs, including a cycle, is valid for a shared checkpoint.
        private static string BindCatalog(string[] p)
        {
            if (sNativeRole != "off" || sMirrorEpoch != null || p.Length != 2)
                throw new InvalidOperationException("Bind only before entering the guest world");
            string text;
            if (p[0] == "pages")
            {
                if (sMirrorBuffer == null) throw new InvalidOperationException("Missing binding pages");
                text = sMirrorBuffer.ToString();
                sMirrorBuffer = null;
            }
            else text = ReadBulk(uint.Parse(p[0], Inv));
            int count = int.Parse(p[1], Inv);
            if (count < 0 || count > 32768) throw new InvalidOperationException("Invalid binding count");
            Dictionary<string, GameObject> aliases = new Dictionary<string, GameObject>();
            Dictionary<GameObject, string> reverse = new Dictionary<GameObject, string>();
            foreach (string row in text.Split('\n'))
            {
                if (row.Length == 0) continue;
                string[] pair = row.Split('\t');
                if (pair.Length != 2 || !pair[0].StartsWith("o:") || !pair[1].StartsWith("o:") ||
                    pair[0].Length < 3 || pair[0].Length > 100 || aliases.Count >= count)
                    throw new InvalidOperationException("Invalid object binding");
                GameObject local = NativeTarget(pair[1]);
                if (aliases.ContainsKey(pair[0]) || reverse.ContainsKey(local))
                    throw new InvalidOperationException("Duplicate object binding");
                aliases.Add(pair[0], local); reverse.Add(local, pair[0]);
            }
            if (aliases.Count != count) throw new InvalidOperationException("Incomplete object bindings");
            foreach (string id in aliases.Keys)
                if (NativeObjects.ContainsKey(id) && !reverse.ContainsKey(NativeObjects[id]))
                    throw new InvalidOperationException("Object alias collision");
            foreach (GameObject local in reverse.Keys)
            {
                string old = NativeIds[local];
                NativeObjects.Remove(old); MirrorManaged.Remove(old);
            }
            foreach (KeyValuePair<string, GameObject> pair in aliases)
            {
                NativeObjects.Add(pair.Key, pair.Value); NativeIds[pair.Value] = pair.Key; MirrorManaged[pair.Key] = true;
            }
            return count.ToString(Inv);
        }

        private static bool Different(Vector3 a, Vector3 b)
        {
            return Math.Abs(a.x - b.x) > 0.00001f || Math.Abs(a.y - b.y) > 0.00001f || Math.Abs(a.z - b.z) > 0.00001f;
        }

        private static void ApplyTransform(GameObject obj, string[] fields, int forwardIndex)
        {
            Vector3 position = NativeVector(fields, 4);
            if (Different(position, obj.Position)) obj.SetPosition(position);
            if (fields.Length < forwardIndex + 3) return;
            Vector3 forward = NativeVector(fields, forwardIndex);
            if (Different(forward, obj.ForwardVector)) obj.SetForward(forward);
        }

        private static string AppendMirrorPart(string[] p)
        {
            if (sMirrorBuffer == null || p.Length != 2 || int.Parse(p[0], Inv) != sMirrorBuffer.Length)
                throw new InvalidOperationException("Mirror part offset mismatch");
            string part = Encoding.UTF8.GetString(Convert.FromBase64String(p[1]));
            if (sMirrorBuffer.Length + part.Length > 8 * 1024 * 1024)
                throw new InvalidOperationException("Mirror frame too large");
            sMirrorBuffer.Append(part);
            return sMirrorBuffer.Length.ToString(Inv);
        }

        private static string MirrorOperation(string op, string[] p)
        {
            if (op == "mirror_bind_begin" || op == "mirror_bind_part")
            {
                if (sNativeRole != "off" || sMirrorEpoch != null)
                    throw new InvalidOperationException("Bind only before entering the guest world");
                if (op == "mirror_bind_begin") { sMirrorBuffer = new StringBuilder(); return "begun"; }
                return AppendMirrorPart(p);
            }
            if (op == "mirror_bind_bulk") return BindCatalog(p);
            if (op == "mirror_status") return B64(sMirrorEpoch ?? "") + "\t" + sMirrorRevision.ToString(Inv);
            if (op == "bind")
            {
                if (sNativeRole == "host") throw new InvalidOperationException("Cannot bind remote IDs on the host");
                GameObject local = NativeTarget(p[1]);
                if (p[0] == p[1]) { MirrorManaged[p[0]] = true; return "bound"; }
                if (NativeObjects.ContainsKey(p[0])) throw new InvalidOperationException("Object alias collision");
                NativeObjects.Remove(p[1]); MirrorManaged.Remove(p[1]); NativeObjects[p[0]] = local; NativeIds[local] = p[0]; MirrorManaged[p[0]] = true;
                return "bound";
            }
            if (sNativeRole != "guest") throw new InvalidOperationException("Guest role required for world application");
            if (op == "mirror_bulk" || op == "mirror_delta")
            {
                if (op == "mirror_delta" && (p.Length != 5 || sMirrorRevision == 0 ||
                    long.Parse(p[3], Inv) != sMirrorRevision || int.Parse(p[4], Inv) != MirrorManaged.Count))
                    throw new InvalidOperationException("Stale object delta baseline");
                string text = ReadBulk(uint.Parse(p[2], Inv));
                MirrorOperation("mirror_begin", new string[] { p[0], p[1] });
                sObjectDelta = op == "mirror_delta";
                return CommitMirror(text);
            }
            if (op == "mirror_begin")
            {
                if (sMirrorEpoch != null && sMirrorEpoch != p[0]) throw new InvalidOperationException("Host world changed; reload common checkpoint");
                sMirrorEpoch = p[0]; sPendingRevision = long.Parse(p[1], Inv);
                if (sPendingRevision < sMirrorRevision) throw new InvalidOperationException("Mirror revision moved backwards");
                if (p.Length != 2 && (p.Length != 4 || sMirrorRevision == 0 ||
                    long.Parse(p[2], Inv) != sMirrorRevision || int.Parse(p[3], Inv) != MirrorManaged.Count))
                    throw new InvalidOperationException("Stale paged object delta");
                sObjectDelta = p.Length == 4; sMirrorBuffer = new StringBuilder(); return "begun";
            }
            if (op == "mirror_part") return AppendMirrorPart(p);
            if (op != "mirror_commit" || sMirrorBuffer == null) throw new InvalidOperationException("Invalid mirror operation");
            return CommitMirror(sMirrorBuffer.ToString());
        }

        private static string CommitMirror(string text)
        {
            if (sPendingRevision == sMirrorRevision) { sMirrorBuffer = null; return sMirrorRevision.ToString(Inv); }
            string[] lines = text.Split('\n');
            Dictionary<string, Placement> placements = ParsePlacements(lines);
            Dictionary<string, List<Sims3.UI.Hud.IInteractionInstance>> queues = ParseHudQueues(lines);
            long visualFloor = -1, visualHead = -1;
            string[] clock = null;
            long delta = 0;
            Dictionary<string, bool> objects = new Dictionary<string, bool>();
            Dictionary<string, bool> identities = new Dictionary<string, bool>();
            // Validate identities, numbers and available bindings before touching live state.
            foreach (string line in lines)
            {
                if (line.Length == 0) continue;
                string[] f = line.Split('\t');
                if (f[0] == "T")
                {
                    if (clock != null || f.Length != 5) throw new InvalidOperationException("Invalid mirror clock");
                    clock = f;
                    delta = long.Parse(clock[3], Inv) - SimClock.CurrentTicks;
                    if (delta < -75) throw new InvalidOperationException("Guest clock is ahead; checkpoint reload required to avoid rewinding alarms");
                    continue;
                }
                if (f[0] == "W")
                {
                    if (f.Length != 3 || visualFloor != -1) throw new InvalidOperationException("Invalid presentation window");
                    visualFloor = long.Parse(f[1], Inv); visualHead = long.Parse(f[2], Inv);
                    if (visualFloor < 0 || visualHead < visualFloor || (sPresentationReady && visualHead < sVisualApplied)) throw new InvalidOperationException("Presentation clock moved backwards");
                    continue;
                }
                if (f[0] == "S") { NativeActor(f[1], f[2]); NativeVector(f, 4); }
                else if (f[0] == "O")
                {
                    if (f.Length != 9 && f.Length != 12 && f.Length != 13 && f.Length != 14) throw new InvalidOperationException("Invalid object frame");
                    if (f.Length >= 13 && !ValidObjectIdentity(f[12])) throw new InvalidOperationException("Invalid object identity");
                    if (f.Length >= 13)
                    {
                        if (identities.ContainsKey(f[12])) throw new InvalidOperationException("Duplicate object identity");
                        identities.Add(f[12], true);
                    }
                    if (objects.ContainsKey(f[1])) throw new InvalidOperationException("Duplicate mirror object");
                    if (sObjectDelta && !MirrorManaged.ContainsKey(f[1])) throw new InvalidOperationException("Unknown delta object");
                    objects.Add(f[1], true); NativeVector(f, 4);
                    string[] key = Encoding.UTF8.GetString(Convert.FromBase64String(f[2])).Split(',');
                    ulong.Parse(key[0], Inv); uint.Parse(key[1], Inv); uint.Parse(key[2], Inv);
                    bool inInventory = placements.ContainsKey(f[1]) && placements[f[1]].Inventory;
                    if ((f[8] == "1") != inInventory) throw new InvalidOperationException("Inventory ownership disagrees with frame");
                }
                else if (f[0] != "T" && f[0] != "H" && f[0] != "Q" && f[0] != "P" && f[0] != "V" && f[0] != "B" && f[0] != "I" && f[0] != "A") throw new InvalidOperationException("Unsupported mirror record");
            }
            if (clock == null) throw new InvalidOperationException("Missing mirror clock");
            if (visualFloor < 0) throw new InvalidOperationException("Missing presentation window");
            sApplyDepth++;
            try
            {
                foreach (string line in lines)
                {
                    if (line.Length == 0) continue;
                    string[] f = line.Split('\t');
                    if (f[0] == "H")
                    {
                        Household household = null;
                        foreach (Household h in Household.sHouseholdList) if (h.HouseholdId.ToString(Inv) == f[1]) { household = h; break; }
                        if (household == null) throw new InvalidOperationException("Mirror household absent");
                        int change = int.Parse(f[2], Inv) - household.FamilyFunds;
                        if (change != 0) household.ModifyFamilyFunds(change);
                    }
                    else if (f[0] == "S")
                    {
                        Sim sim = NativeActor(f[1], f[2]);
                        for (int i = 0; i < NativeMotives.Length; i++) if (sim.Motives != null) sim.Motives.SetValue(NativeMotives[i], Coordinate(f[7 + i]));
                    }
                    else if (f[0] == "O")
                    {
                        GameObject obj;
                        if (!NativeObjects.TryGetValue(f[1], out obj) || obj == null || obj.HasBeenDestroyed)
                        {
                            string[] key = Encoding.UTF8.GetString(Convert.FromBase64String(f[2])).Split(',');
                            obj = GlobalFunctions.CreateObjectOutOfWorld(new ResourceKey(ulong.Parse(key[0], Inv), uint.Parse(key[1], Inv), uint.Parse(key[2], Inv))) as GameObject;
                            if (obj == null) throw new InvalidOperationException("Object creation failed");
                            NativeObjects[f[1]] = obj; NativeIds[obj] = f[1]; MirrorManaged[f[1]] = true;
                        }
                        if (f.Length >= 13 && ObjectIdentity(obj) != f[12]) AdoptObjectIdentity(obj, f[12]);
                        if (obj.Charred != (f[7] == "1") && ScalarProperty(obj, "Charred") == null) throw new InvalidOperationException("Charred state has no supported setter");
                    }
                }
                ApplyPlacements(placements);
                foreach (string line in lines)
                {
                    if (line.Length == 0) continue;
                    string[] f = line.Split('\t');
                    // The parent drives attached objects and held props. Transform
                    // free objects only after leaving their previous owner.
                    if ((f[0] == "S" || f[0] == "O") && !placements.ContainsKey(f[1]))
                        ApplyTransform(NativeTarget(f[1]), f, f[0] == "S" ? 13 : 9);
                    else if (f[0] == "P")
                    {
                        GameObject obj = NativeTarget(f[1]); PropertyInfo property = ScalarProperty(obj, f[2]);
                        if (property == null) throw new InvalidOperationException("Object scalar codec mismatch");
                        object value = DecodeVisual(Encoding.UTF8.GetString(Convert.FromBase64String(f[3])), property.PropertyType);
                        if (!object.Equals(property.GetValue(obj, null), value)) property.SetValue(obj, value, null);
                    }
                }
                bool rebuild = !sPresentationReady || sVisualApplied < visualFloor;
                if (!rebuild)
                {
                    try
                    {
                        foreach (string line in lines) if (line.StartsWith("V\t")) ApplyVisual(line.Split('\t'));
                    }
                    catch (MissingVisualBinding) { rebuild = true; }
                }
                if (rebuild)
                {
                    sPresentationReady = false;
                    ResetReplayPresentation();
                    foreach (string line in lines) if (line.StartsWith("B\t")) ApplyVisual(line.Split('\t'));
                    sVisualApplied = visualHead; sPresentationReady = true;
                }
                if (sVisualApplied != visualHead) throw new InvalidOperationException("Incomplete presentation window");
                List<string> removed = new List<string>();
                if (!sObjectDelta)
                    foreach (string id in MirrorManaged.Keys) if (!objects.ContainsKey(id)) removed.Add(id);
                foreach (string id in removed) { GameObject obj = NativeTarget(id); obj.Destroy(); NativeObjects.Remove(id); NativeIds.Remove(obj); MirrorManaged.Remove(id); }
                if (delta > 0) SimClock.StartTime = new DateAndTime(SimClock.StartTime.Ticks + delta);
                int speed = int.Parse(clock[4], Inv);
                Sims3.Gameplay.Gameflow.SetGameSpeed(speed == 0 ? Sims3.SimIFace.Gameflow.GameSpeed.Pause : speed == 1 ? Sims3.SimIFace.Gameflow.GameSpeed.Normal : speed == 2 ? Sims3.SimIFace.Gameflow.GameSpeed.Double : Sims3.SimIFace.Gameflow.GameSpeed.Triple, Sims3.Gameplay.Gameflow.SetGameSpeedContext.GameStates);
                PublishHudQueues(queues);
                sMirrorRevision = sPendingRevision;
                sMirrorBuffer = null;
                return sMirrorRevision.ToString(Inv);
            }
            finally { sApplyDepth--; }
        }
    }
}
