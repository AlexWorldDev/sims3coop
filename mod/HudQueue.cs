// Interface surface researched from Sims3Online QueueMirrorItem (MIT).
// Attribution: third_party/sims3online/SOURCE.txt. No executable interactions here.
using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text;
using Sims3.Gameplay.Abstracts;
using Sims3.Gameplay.Actors;
using Sims3.Gameplay.Interactions;
using Sims3.SimIFace;
using Sims3.UI;
using Sims3.UI.CAS;
using Sims3.UI.Hud;

namespace Sims3Coop
{
    public static partial class Coop
    {
        private static Dictionary<string, List<IInteractionInstance>> HudQueues = new Dictionary<string, List<IInteractionInstance>>();
        private static readonly Dictionary<string, long> HudCancels = new Dictionary<string, long>();
        private static bool GuestHudEnabled(object model)
        { return sNativeRole == "guest" && Sim.ActiveActor != null && Sim.ActiveActor.Household != null && Sim.ActiveActor.Household.HouseholdId == sGuestHousehold; }
        private static List<IInteractionInstance> CurrentHudQueue()
        {
            List<IInteractionInstance> list;
            return Sim.ActiveActor != null && Sim.ActiveActor.SimDescription != null && HudQueues.TryGetValue(Sim.ActiveActor.SimDescription.SimDescriptionId.ToString(Inv), out list)
                ? list : new List<IInteractionInstance>();
        }
        private static object HudList(object ignored) { return new List<IInteractionInstance>(CurrentHudQueue()); }
        private static object HudCurrent(object ignored)
        { foreach (IInteractionInstance item in CurrentHudQueue()) if (((HudItem)item).Running) return item; return null; }
        private static object HudCanCancel(object id)
        { foreach (IInteractionInstance item in CurrentHudQueue()) if (item.Id == (ulong)id) return ((HudItem)item).Cancellable; return false; }
        private static object HudNested(object item) { return item is HudItem && ((HudItem)item).Nested; }
        private static object HudCancel(object id)
        {
            if (!(bool)HudCanCancel(id)) return false;
            string actor = Sim.ActiveActor.SimDescription.SimDescriptionId.ToString(Inv), key = actor + ":" + id;
            if (HudCancels.ContainsKey(key)) return true;
            long sequence;
            try { sequence = OfferGuestIntent("cancel\t" + actor + "\t" + ((ulong)id).ToString(Inv)); }
            catch (Exception ex) { sGuestFault = ex.Message; return false; }
            HudCancels.Add(key, sequence); return true;
        }
        private static void ConfigureHud(Type gate, bool enabled)
        {
            gate.GetField("Hud").SetValue(null, enabled ? new Predicate<object>(GuestHudEnabled) : null);
            string[] names = new string[] { "HudList", "HudCurrent", "HudCanCancel", "HudCancel", "HudNested" };
            Converter<object, object>[] callbacks = new Converter<object, object>[] { HudList, HudCurrent, HudCanCancel, HudCancel, HudNested };
            for (int i = 0; i < names.Length; i++) gate.GetField(names[i]).SetValue(null, enabled ? callbacks[i] : null);
        }
        private static Dictionary<string, List<IInteractionInstance>> ParseHudQueues(string[] lines)
        {
            Dictionary<string, List<IInteractionInstance>> queues = new Dictionary<string, List<IInteractionInstance>>();
            foreach (string line in lines) if (line.StartsWith("S\t")) queues.Add(line.Split('\t')[1], new List<IInteractionInstance>());
            foreach (string line in lines)
            {
                if (!line.StartsWith("Q\t")) continue;
                string[] f = line.Split('\t');
                if ((f.Length != 12 && f.Length != 13) || !queues.ContainsKey(f[1])) throw new InvalidOperationException("Missing HUD queue metadata");
                HudItem item = new HudItem();
                item.IsAutonomous = f.Length == 13 && f[12] == "1";
                item.Actor = NativeTarget(f[1]) as Sim; item.IdValue = ulong.Parse(f[2], Inv); item.Running = f[4] == "running";
                item.Caption = Encoding.UTF8.GetString(Convert.FromBase64String(f[5])); item.Target = f[6]; item.Group = ulong.Parse(f[7], Inv);
                item.Hidden = f[8] == "1"; item.Progress = Coordinate(f[9]); item.Nested = f[10] == "1"; item.Cancellable = f[11] == "1";
                if (item.Progress < -1 || item.Progress > 1 || item.Caption.Length > 512 || queues[f[1]].Count >= 64) throw new InvalidOperationException("Invalid HUD queue entry");
                foreach (IInteractionInstance old in queues[f[1]]) if (old.Id == item.Id) throw new InvalidOperationException("Duplicate HUD interaction ID");
                queues[f[1]].Add(item);
            }
            return queues;
        }
        private static void PublishHudQueues(Dictionary<string, List<IInteractionInstance>> queues)
        {
            HudQueues = queues;
            object model = Responder.Instance == null ? null : Responder.Instance.HudModel;
            MethodInfo notify = model == null ? null : model.GetType().GetMethod("OnInteractionQueueDirtied", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
            if (notify == null) throw new InvalidOperationException("HUD queue refresh API unavailable");
            notify.Invoke(model, null);
        }
        private static void CaptureQueue(StringBuilder output, Sim sim, InteractionInstance interaction)
        {
            IInteractionInstance ui = interaction as IInteractionInstance;
            if (ui == null) throw new InvalidOperationException("Interaction has no HUD contract");
            string caption = ui.GetInteractionNameForUI() ?? interaction.InteractionDefinition.GetType().Name;
            GameObject target = interaction.Target as GameObject;
            string targetId = target == null || target is Sims3.Gameplay.Core.Terrain || target is Sims3.Gameplay.Core.Lot ? "0" : NativeObjectId(target);
            float progress = -1;
            IStage stage = ui.ActiveIStage;
            if (stage != null && stage.VisibleProgress) progress = Math.Max(0, Math.Min(1, stage.PortionComplete(ui)));
            output.Append("Q\t").Append(NativeObjectId(sim)).Append('\t').Append(ui.Id.ToString(Inv)).Append('\t')
                .Append(B64(interaction.InteractionDefinition.GetType().FullName)).Append('\t').Append(interaction == sim.CurrentInteraction ? "running" : "queued")
                .Append('\t').Append(B64(caption)).Append('\t').Append(targetId).Append('\t').Append(ui.GroupId.ToString(Inv))
                .Append('\t').Append(ui.Hidden ? "1" : "0").Append('\t').Append(F(progress)).Append("\t0\t").Append(ui.Cancelled ? "0" : "1").Append('\t').Append(ui.Autonomous ? "1" : "0").Append('\n');
        }
        private sealed class HudItem : IInteractionInstance
        {
            public Sim Actor; public ulong IdValue, Group; public string Caption, Target;
            public bool Running, Nested, Cancellable, IsAutonomous; public float Progress;
            public ulong Id { get { return IdValue; } }
            public ulong GroupId { get { return Group == 0 ? Id : Group; } }
            public ITone CurrentITone { get { return null; } set { } }
            public bool Cancelled { get { return false; } }
            public bool Autonomous { get { return IsAutonomous; } }
            private bool mHidden, mCaption;
            public bool Hidden { get { return mHidden; } set { mHidden = value; } }
            public bool UpdateCaption { get { return mCaption; } set { mCaption = value; } }
            public List<IStage> IStages { get { List<IStage> value = new List<IStage>(); if (Progress >= 0) value.Add(new HudStage(this)); return value; } }
            public IStage ActiveIStage { get { return Progress < 0 ? null : new HudStage(this); } set { } }
            public bool StandardEntryCalled { get { return true; } }
            public object IInstanceActor { get { return Actor; } }
            public bool IsWorkingInCareerInteraction { get { return false; } }
            public bool IsSocialInteraction { get { return false; } }
            public string DefaultToneText { get { return ""; } }
            public string DefaultToneDescription { get { return ""; } }
            public ISimDescription TargetActorSimDescription { get { return null; } }
            public ObjectGuid InstanceActorGuid { get { return Actor == null ? new ObjectGuid(0) : Actor.ObjectId; } }
            public List<InteractionToneDisplay> AvailableTonesForDisplay() { return null; }
            public string GetInteractionNameForUI() { return Caption; }
            public void RemoveInteractionByRef() { }
            public ThumbnailKey GetIconKey()
            { try { return Target == "0" ? default(ThumbnailKey) : NativeTarget(Target).GetThumbnailKey(); } catch { return default(ThumbnailKey); } }
        }
        private sealed class HudStage : IStage
        {
            private readonly HudItem item;
            public HudStage(HudItem value) { item = value; }
            public bool VisibleProgress { get { return true; } }
            public bool Selectable { get { return false; } }
            public bool IsComplete(IInteractionInstance value) { return false; }
            public float TotalTime() { return 1; }
            public float PortionComplete(IInteractionInstance value) { return item.Progress; }
            public float TimeRemaining(IInteractionInstance value) { return 1 - item.Progress; }
            public ResourceKey GetIconKey() { return default(ResourceKey); }
        }
    }
}
