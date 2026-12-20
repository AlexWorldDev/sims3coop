// TEST DOUBLE ONLY. These signatures let the real mod source run in a synthetic
// process. Passing this fixture is NOT evidence that the game API is compatible.
using System;
using System.Collections.Generic;
using System.Threading;

public abstract class FixtureUIBase : Sims3.UI.Hud.IInteractionInstance
{
    private Sims3.Gameplay.Interactions.InteractionInstance Self { get { return (Sims3.Gameplay.Interactions.InteractionInstance)this; } }
    public ulong Id { get { return Self.Id; } }
    public ulong GroupId { get { return Id; } }
    public Sims3.UI.Hud.ITone CurrentITone { get; set; }
    public bool Cancelled { get { return false; } }
    public bool Autonomous { get { return (Self.mFlags & Sims3.Gameplay.Interactions.InteractionFlags.Autonomous) != 0; } }
    public bool Hidden { get; set; }
    public bool UpdateCaption { get; set; }
    public List<Sims3.UI.Hud.IStage> IStages { get { return new List<Sims3.UI.Hud.IStage>(); } }
    public Sims3.UI.Hud.IStage ActiveIStage { get; set; }
    public bool StandardEntryCalled { get { return true; } }
    public object IInstanceActor { get { return Self.InstanceActor; } }
    public bool IsWorkingInCareerInteraction { get { return false; } }
    public bool IsSocialInteraction { get { return false; } }
    public string DefaultToneText { get { return ""; } }
    public string DefaultToneDescription { get { return ""; } }
    public Sims3.UI.CAS.ISimDescription TargetActorSimDescription { get { return null; } }
    public Sims3.SimIFace.ObjectGuid InstanceActorGuid { get { return ((Sims3.Gameplay.Actors.Sim)Self.InstanceActor).ObjectId; } }
    public List<Sims3.UI.Hud.InteractionToneDisplay> AvailableTonesForDisplay() { return null; }
    public string GetInteractionNameForUI() { return Self.InteractionDefinition.GetType().Name; }
    public void RemoveInteractionByRef() { }
    public Sims3.SimIFace.ThumbnailKey GetIconKey() { return new Sims3.SimIFace.ThumbnailKey(); }
}
public class FixtureChoice : Sims3.Gameplay.Interactions.InteractionDefinition
{
    public int Variant;
    public FixtureChoice(int variant) { Variant=variant; }
    public override string GetInteractionName(Sims3.Gameplay.Actors.Sim actor,Sims3.Gameplay.Interfaces.IGameObject target,Sims3.Gameplay.Autonomy.InteractionObjectPair pair) { return "Read"; }
    public override string[] GetPath(bool female) { return new string[]{"Books"}; }
}
public static class FixtureWorld { public static int Ticks; public static void Tick() { Ticks++; } }
namespace Sims3.UI.CAS { public interface ISimDescription { } }
namespace Sims3.SimIFace { public struct ThumbnailKey { } }
namespace Sims3.UI.Hud
{
    public interface ITone { }
    public class InteractionToneDisplay { }
    public interface IStage
    {
        bool VisibleProgress { get; } bool Selectable { get; }
        bool IsComplete(IInteractionInstance i); float TotalTime(); float PortionComplete(IInteractionInstance i);
        float TimeRemaining(IInteractionInstance i); Sims3.SimIFace.ResourceKey GetIconKey();
    }
    public interface IInteractionInstance
    {
        ulong Id { get; } ulong GroupId { get; } ITone CurrentITone { get; set; }
        bool Cancelled { get; } bool Autonomous { get; } bool Hidden { get; set; } bool UpdateCaption { get; set; }
        List<IStage> IStages { get; } IStage ActiveIStage { get; set; } bool StandardEntryCalled { get; }
        object IInstanceActor { get; } bool IsWorkingInCareerInteraction { get; } bool IsSocialInteraction { get; }
        string DefaultToneText { get; } string DefaultToneDescription { get; } Sims3.UI.CAS.ISimDescription TargetActorSimDescription { get; }
        Sims3.SimIFace.ObjectGuid InstanceActorGuid { get; } List<InteractionToneDisplay> AvailableTonesForDisplay();
        string GetInteractionNameForUI(); void RemoveInteractionByRef(); Sims3.SimIFace.ThumbnailKey GetIconKey();
    }
}
namespace Sims3.Gameplay.UI
{
    public class HudModel
    {
        public int Refreshes;
        public void OnInteractionQueueDirtied() { Refreshes++; }
        public List<Sims3.UI.Hud.IInteractionInstance> GetInteractionList()
        { var list=new List<Sims3.UI.Hud.IInteractionInstance>(); foreach(var item in Sims3.Gameplay.Actors.Sim.ActiveActor.InteractionQueue.InteractionList) list.Add(item); return list; }
        public Sims3.UI.Hud.IInteractionInstance GetCurrentInteraction() { return Sims3.Gameplay.Actors.Sim.ActiveActor.CurrentInteraction; }
        public bool IsInteractionCancellableByPlayer(ulong id) { return true; }
        public bool CancelInteraction(ulong id) { return false; }
        public bool IsNestedInteractionForCurrentPosture(Sims3.UI.Hud.IInteractionInstance item) { return false; }
    }
}
namespace Sims3.Gameplay.Utilities
{
    public delegate void AlarmCallback();
    public class AlarmManager
    {
        public AlarmCallback Callback;
        public void Simulate() { if(Callback!=null) Callback(); }
    }
}

namespace Sims3.SimIFace
{
    [AttributeUsage(AttributeTargets.All)] public sealed class TunableAttribute : Attribute { }
    [AttributeUsage(AttributeTargets.All)] public sealed class PersistableAttribute : Attribute { }
    [AttributeUsage(AttributeTargets.Field)] public sealed class PersistableStaticAttribute : Attribute { }
    public struct Vector3
    {
        public float x, y, z;
        public Vector3(float a, float b, float c) { x = a; y = b; z = c; }
    }
    public struct ObjectGuid
    {
        public ulong Value;
        public bool IsValid { get { return Value != 0; } }
        public ObjectGuid(ulong value) { Value = value; }
        public T ObjectFromId<T>() where T : class { ulong id=Value; return Sims3.Gameplay.Queries.All.Find(o => o.ObjectId.Value == id) as T; }
    }
    public struct ResourceKey
    {
        public ulong InstanceId; public uint TypeId, GroupId;
        public ResourceKey(ulong i, uint t, uint g) { InstanceId = i; TypeId = t; GroupId = g; }
        public override string ToString() { return "SYNTHETIC_RESOURCE"; }
    }
    public struct DateAndTime { public long Ticks; public DateAndTime(long ticks) { Ticks=ticks; } }
    public enum Slot : uint { Hand=7, Surface=11 }
    public static class Slots
    {
        private class Placement { public ulong Parent; public uint Slot; public bool Occupy, Bone; }
        private static Dictionary<ulong,Placement> values=new Dictionary<ulong,Placement>();
        public static ObjectGuid GetParentId(ObjectGuid obj) { return new ObjectGuid(values.ContainsKey(obj.Value) ? values[obj.Value].Parent : 0); }
        public static Slot GetParentSlot(ObjectGuid obj,ref bool bone) { bone=values.ContainsKey(obj.Value) && values[obj.Value].Bone; return (Slot)(values.ContainsKey(obj.Value) ? values[obj.Value].Slot : 0); }
        public static bool IsSuccess(int result) { return result==0; }
        public static int AttachToBone(ObjectGuid child,ObjectGuid parent,uint slot,bool occupy,ref Vector3 offset,ref Vector3 axis,float angle)
        { int result=AttachToSlot(child,parent,slot,occupy,false); if(result==0) values[child.Value].Bone=true; return result; }
        public static Slot[] GetContainmentSlotNames(ObjectGuid parent)
        { var slots=new List<Slot>(); foreach(var p in values.Values) if(p.Parent==parent.Value) slots.Add((Slot)p.Slot); return slots.ToArray(); }
        public static ObjectGuid GetContainedObject(ObjectGuid parent,uint slot)
        { foreach(var p in values) if(p.Value.Parent==parent.Value && p.Value.Slot==slot && p.Value.Occupy) return new ObjectGuid(p.Key); return new ObjectGuid(0); }
        public static ObjectGuid[] GetChildren(ObjectGuid parent,Slot slot)
        { var result=new List<ObjectGuid>(); foreach(var p in values) if(p.Value.Parent==parent.Value && p.Value.Slot==(uint)slot) result.Add(new ObjectGuid(p.Key)); return result.ToArray(); }
        public static int AttachToSlot(ObjectGuid child,ObjectGuid parent,uint slot,bool occupy,bool force)
        { foreach(var p in values) if(occupy && p.Value.Occupy && p.Key!=child.Value && p.Value.Parent==parent.Value && p.Value.Slot==slot) return 1;
          var obj=child.ObjectFromId<Sims3.Gameplay.Abstracts.GameObject>(); if(obj==null || obj.InInventory) return 2;
          values[child.Value]=new Placement { Parent=parent.Value, Slot=slot, Occupy=occupy }; return 0; }
        public static void DetachFromSlot(ObjectGuid obj) { values.Remove(obj.Value); }
    }
    public static class Gameflow { public enum GameSpeed { Pause, Normal, Double, Triple } }
    public class LoadSaveFileInfo : IDisposable { public string ID; public void Dispose() { } }
    public static class LoadSaveManager
    {
        public static LoadSaveFileInfo CreateLoadSaveFileInfo(string name) { return new LoadSaveFileInfo { ID = name }; }
        public static uint SaveGame(LoadSaveFileInfo info, bool travel) { return 0; }
    }
    public static class World
    {
        public static event EventHandler OnWorldLoadFinishedEventHandler;
        public static event EventHandler OnStartupAppEventHandler;
        public static event EventHandler OnWorldQuitEventHandler;
        public static void Startup() { if(OnStartupAppEventHandler!=null) OnStartupAppEventHandler(null,EventArgs.Empty); }
        public static void Loaded() { if(OnWorldLoadFinishedEventHandler!=null) OnWorldLoadFinishedEventHandler(null,EventArgs.Empty); }
        public static void Quit() { if(OnWorldQuitEventHandler!=null) OnWorldQuitEventHandler(null,EventArgs.Empty); }
    }
    public static class StopWatch { public enum TickStyles { Seconds } }
    public static class Simulator
    {
        public static Queue<FixtureTask> Tasks = new Queue<FixtureTask>();
        public static void AddObject(object task) { Tasks.Enqueue((FixtureTask)task); }
    }
}
namespace Sims3.Gameplay.Utilities
{
    public static class SimClock { public static long CurrentTicks = 1000; public static Sims3.SimIFace.DateAndTime StartTime; }
}
namespace Sims3.Gameplay
{
    public delegate void Function();
    public class OneShotFunctionTask : FixtureTask
    {
        public OneShotFunctionTask(Function action, Sims3.SimIFace.StopWatch.TickStyles style, float delay)
        { Action = new Action(action.Invoke); Sims3.UI.UIManager.TaskCount++; }
    }
}
public abstract class FixtureTask { public Action Action; }
namespace Sims3.UI
{
    public delegate void Function();
    public static class UIManager { public static uint TaskCount; }
    public class OneShotFunctionTask : FixtureTask
    {
        public OneShotFunctionTask(Function action,Sims3.SimIFace.StopWatch.TickStyles style,float delay,bool pauseOnModal,bool pauseWithSimulator)
        {
            if(pauseOnModal || pauseWithSimulator) throw new Exception("Bridge must run during pauses/modal UI");
            Action=new Action(action.Invoke);
        }
    }
}
namespace Sims3.Gameplay.CAS
{
    public class Household
    {
        public static Household ActiveHousehold;
        public static List<Household> sHouseholdList = new List<Household>();
        public ulong HouseholdId;
        public int FamilyFunds;
        public string Name;
        public Sims3.Gameplay.Core.Lot LotHome;
        public void ModifyFamilyFunds(int delta) { FamilyFunds += delta; }
    }
    public class SimDescription
    {
        public static Dictionary<ulong, SimDescription> All = new Dictionary<ulong, SimDescription>();
        public ulong SimDescriptionId;
        public Sims3.Gameplay.CAS.Household Household;
        public Sims3.Gameplay.Actors.Sim CreatedSim;
        public static SimDescription Find(ulong id) { return All.ContainsKey(id) ? All[id] : null; }
    }
}
namespace Sims3.Gameplay.Core
{
    public class Lot : Sims3.Gameplay.Abstracts.GameObject { public ulong LotId; }
    public class Terrain : Sims3.Gameplay.Abstracts.GameObject
    {
        public static Terrain Singleton = new Terrain();
        public class GoHere : Sims3.Gameplay.Interactions.InteractionInstance
        {
            private Sims3.Gameplay.Autonomy.InteractionPriority priority = new Sims3.Gameplay.Autonomy.InteractionPriority(Sims3.Gameplay.Autonomy.InteractionPriorityLevel.UserDirected) { Value=-1 };
            public Sims3.Gameplay.Autonomy.InteractionPriority GetPriority() { return priority; }
            public void SetPriority(Sims3.Gameplay.Autonomy.InteractionPriority value) { priority=value; }
            public bool ShouldReplace(Sims3.Gameplay.Interactions.InteractionInstance old) { return old is GoHere; }
            private Sims3.SimIFace.Vector3 mDestination;
            public static Sims3.Gameplay.Interactions.InteractionDefinition GetSingleton(Sims3.Gameplay.Actors.Sim sim, Sims3.SimIFace.Vector3 pos)
            { return new RouteDefinition(); }
            public void SetDestination(Sims3.SimIFace.Vector3 pos, bool flag) { mDestination = pos; }
        }
        public class RouteDefinition : Sims3.Gameplay.Interactions.InteractionDefinition
        {
            public override Sims3.Gameplay.Interactions.InteractionInstance CreateInstance(Sims3.Gameplay.Abstracts.GameObject target, Sims3.Gameplay.Actors.Sim actor, Sims3.Gameplay.Autonomy.InteractionPriority priority, bool a, bool b)
            { return new GoHere { Id = Next(), InteractionDefinition = this, InstanceActor=actor, Target=target }; }
        }
    }
    public static class LotManager { public static List<Sims3.Gameplay.Actors.Sim> Actors = new List<Sims3.Gameplay.Actors.Sim>(); }
}
namespace Sims3.Gameplay.Actors
{
    public class AutonomyDouble
    {
        public int Disabled;
        public void IncrementAutonomyDisabled() { Disabled++; }
        public void DecrementAutonomyDisabled() { Disabled--; }
    }
    public class MotivesDouble { public bool Frozen; public void FreezeDecayEverythingExcept(bool value) { Frozen=value; } public float GetValue(Sims3.Gameplay.ActorSystems.CommodityKind kind) { return 20; } public void SetValue(Sims3.Gameplay.ActorSystems.CommodityKind kind, float value) { } }
    public class Sim : Sims3.Gameplay.Abstracts.GameObject
    {
        public static Sim ActiveActor;
        public bool IsFemale;
        public Sim() { Inventory=new Sims3.Gameplay.Inventory(this); }
        public Sims3.Gameplay.CAS.SimDescription SimDescription;
        public Sims3.Gameplay.CAS.Household Household;
        public Sims3.Gameplay.Interactions.InteractionInstance CurrentInteraction;
        public MotivesDouble Motives = new MotivesDouble();
        public AutonomyDouble Autonomy = new AutonomyDouble();
        public Sims3.Gameplay.ActorSystems.InteractionQueue InteractionQueue = new Sims3.Gameplay.ActorSystems.InteractionQueue();
    }
}

namespace Sims3.Gameplay.Abstracts
{
    public class GameObject : Sims3.Gameplay.Interfaces.IGameObject
    {
        public GameObject() { ItemComp=new Sims3.Gameplay.ObjectComponents.ItemComponent(); }
        public Sims3.SimIFace.ObjectGuid ObjectId;
        public Sims3.SimIFace.Vector3 Position;
        public Sims3.SimIFace.Vector3 ForwardVector=new Sims3.SimIFace.Vector3(0,0,1);
        public Sims3.Gameplay.Core.Lot LotCurrent;
        public bool HasBeenDestroyed, Charred, InInventory;
        public Sims3.Gameplay.Inventory Inventory;
        public Sims3.Gameplay.ObjectComponents.ItemComponent ItemComp;
        Sims3.SimIFace.ObjectGuid Sims3.Gameplay.Interfaces.IGameObject.ObjectId { get { return ObjectId; } }
        Sims3.Gameplay.ObjectComponents.ItemComponent Sims3.Gameplay.Interfaces.IGameObject.ItemComp { get { return ItemComp; } }
        public Sims3.SimIFace.ThumbnailKey GetThumbnailKey() { return new Sims3.SimIFace.ThumbnailKey(); }
        public bool IsOn { get; set; }
        public Sims3.SimIFace.ResourceKey Resource = new Sims3.SimIFace.ResourceKey(1,2,3);
        public void SetPosition(Sims3.SimIFace.Vector3 position) { Position = position; }
        public void SetForward(Sims3.SimIFace.Vector3 value) { ForwardVector = value; }
        public void Destroy() { if(ItemComp.InventoryParent!=null) ItemComp.InventoryParent.TryToRemove(this,false); Sims3.SimIFace.Slots.DetachFromSlot(ObjectId); HasBeenDestroyed=true; Sims3.Gameplay.Queries.All.Remove(this); }
        public Sims3.SimIFace.ResourceKey GetResourceKey() { return Resource; }
        public List<Sims3.Gameplay.Autonomy.InteractionObjectPair> GetAllInteractionsForActor(Sims3.Gameplay.Actors.Sim actor)
        { return new List<Sims3.Gameplay.Autonomy.InteractionObjectPair> { new Sims3.Gameplay.Autonomy.InteractionObjectPair { InteractionDefinition=new FixtureChoice(1), Target=this }, new Sims3.Gameplay.Autonomy.InteractionObjectPair { InteractionDefinition=new FixtureChoice(2), Target=this } }; }
        public List<Sims3.Gameplay.Autonomy.InteractionObjectPair> GetAllInventoryInteractionsForActor(Sims3.Gameplay.Actors.Sim actor)
        { return GetAllInteractionsForActor(actor); }
        public List<Sims3.Gameplay.Autonomy.InteractionObjectPair> GetCharredInteractions(Sims3.Gameplay.Actors.Sim actor) { return GetAllInteractionsForActor(actor); }
    }
}
namespace Sims3.Gameplay.Autonomy
{
    public class InteractionObjectPair { public Sims3.Gameplay.Interactions.InteractionDefinition InteractionDefinition; public Sims3.Gameplay.Interfaces.IGameObject Target; }
    public class Autonomy { public int Updates; public void Update() { Updates++; } }
    public enum InteractionPriorityLevel { UserDirected }
    public class InteractionPriority { public InteractionPriorityLevel Level; public float Value; public InteractionPriority(InteractionPriorityLevel level) { Level=level; } }
}
namespace Sims3.Gameplay.ActorSystems
{
    public enum CommodityKind { Hunger, Energy, Bladder, Social, Hygiene, Fun }
    public class InteractionQueue
    {
        public List<Sims3.Gameplay.Interactions.InteractionInstance> InteractionList = new List<Sims3.Gameplay.Interactions.InteractionInstance>();
        public bool ProcessOne() { return InteractionList.Count > 0 && InteractionList[0].Run(); }
        public void CancelAllInteractions() { InteractionList.Clear(); }
        public bool Add(Sims3.Gameplay.Interactions.InteractionInstance interaction) { return InsertInteraction(interaction, InteractionList.Count); }
        private bool InsertInteraction(Sims3.Gameplay.Interactions.InteractionInstance interaction, int index)
        {
            InteractionList.Insert(index, interaction);
            // The game walks backwards through the entire list on each add.
            for(int i=InteractionList.Count-1;i>0;i--)
            {
                var next=InteractionList[i] as Sims3.Gameplay.Core.Terrain.GoHere;
                var previous=InteractionList[i-1] as Sims3.Gameplay.Core.Terrain.GoHere;
                if(previous!=null && (next!=null ? next.ShouldReplace(previous) : previous.GetPriority().Value < 0))
                    InteractionList.RemoveAt(i-1);
            }
            return true;
        }
        public void CancelInteraction(Sims3.Gameplay.Interactions.InteractionInstance interaction, bool flag) { InteractionList.Remove(interaction); }
    }
}
namespace Sims3.Gameplay.Interactions
{
    public enum InteractionFlags : short { Autonomous=1, Continuation=8, UserDirected=64 }
    public class InteractionInstance : FixtureUIBase { public bool RunInteraction() { return Run(); } public static int Runs; public virtual bool Run() { Runs++; return true; } public List<object> SelectedObjects; public Sims3.Gameplay.Autonomy.InteractionObjectPair InteractionObjectPair; public ulong Id; public InteractionDefinition InteractionDefinition; public object InstanceActor; public Sims3.Gameplay.Abstracts.GameObject Target; public InteractionFlags mFlags; }

    public class InteractionDefinition
    {
        public virtual string GetInteractionName(Sims3.Gameplay.Actors.Sim actor,Sims3.Gameplay.Interfaces.IGameObject target,Sims3.Gameplay.Autonomy.InteractionObjectPair pair) { return GetType().Name; }
        public virtual string[] GetPath(bool female) { return new string[0]; }
        private static ulong sNext;
        protected static ulong Next() { return ++sNext; }
        public virtual InteractionInstance CreateInstance(Sims3.Gameplay.Abstracts.GameObject target, Sims3.Gameplay.Actors.Sim actor, Sims3.Gameplay.Autonomy.InteractionPriority priority, bool a, bool b)
        { return new InteractionInstance { Id = Next(), InteractionDefinition = this, InstanceActor=actor, Target=target, mFlags=b ? InteractionFlags.UserDirected : 0 }; }
    }
}
namespace Sims3.Gameplay
{
    public class Inventory
    {
        public Sims3.Gameplay.Interfaces.IGameObject Owner;
        private List<Sims3.Gameplay.Interfaces.IGameObject> items=new List<Sims3.Gameplay.Interfaces.IGameObject>();
        public int TemporaryAdds;
        public Inventory(Sims3.Gameplay.Interfaces.IGameObject owner) { Owner=owner; }
        public List<T> FindAll<T>(bool hidden) where T : class
        { var result=new List<T>(); foreach(var item in items) if(item is T) result.Add(item as T); return result; }
        public bool TryToAdd(Sims3.Gameplay.Interfaces.IGameObject value) { return TryToAddTemporary(value); }
        public bool TryToAddTemporary(Sims3.Gameplay.Interfaces.IGameObject value)
        { var obj=value as Sims3.Gameplay.Abstracts.GameObject; if(obj==null || (obj.ItemComp.InventoryParent!=null && obj.ItemComp.InventoryParent!=this)) return false;
          if(!items.Contains(value)) items.Add(value); obj.ItemComp.InventoryParent=this; obj.InInventory=true; TemporaryAdds++; return true; }
        public bool TryToRemove(Sims3.Gameplay.Interfaces.IGameObject value,bool place)
        { if(!items.Remove(value)) return false; var obj=(Sims3.Gameplay.Abstracts.GameObject)value; obj.ItemComp.InventoryParent=null; obj.InInventory=false; return true; }
    }
    public static class Gameflow
    {
        public enum SetGameSpeedContext { GameStates }
        public static Sims3.SimIFace.Gameflow.GameSpeed CurrentGameSpeed;
        public static void SetGameSpeed(Sims3.SimIFace.Gameflow.GameSpeed speed, SetGameSpeedContext context) { CurrentGameSpeed = speed; }
    }
    public static class GameStates { public static bool HasTravelData; public static string MovingWorldName, LoadFileName; }
    public static class Queries
    {
        public static List<Sims3.Gameplay.Abstracts.GameObject> All = new List<Sims3.Gameplay.Abstracts.GameObject>();
        public static T[] GetObjects<T>() where T : class { return All.FindAll(o => o is T).ConvertAll(o => o as T).ToArray(); }
    }
    public static class GlobalFunctions
    {
        public static object CreateObjectOutOfWorld(Sims3.SimIFace.ResourceKey key)
        { var obj=new Sims3.Gameplay.Abstracts.GameObject { Resource=key, ObjectId=new Sims3.SimIFace.ObjectGuid((ulong)(10000+Queries.All.Count)) }; Queries.All.Add(obj); return obj; }
    }
}
namespace Sims3.Gameplay.Interfaces
{
    public interface IGameObject { Sims3.SimIFace.ObjectGuid ObjectId { get; } Sims3.Gameplay.ObjectComponents.ItemComponent ItemComp { get; } }
}
namespace Sims3.Gameplay.ObjectComponents
{
    public class ItemComponent { public Sims3.Gameplay.Inventory InventoryParent; }
}
namespace Sims3.UI
{
    public interface IOptionsModel
    {
        bool CanSaveGame(); bool SaveGameInProgress { get; }
        string SaveName { get; set; } bool SaveGame(bool synchronous,bool newFile,bool showSaveAs);
    }
    public class OptionsDouble : IOptionsModel
    {
        public bool CanSaveGame() { return true; }
        public bool SaveGameInProgress { get { return false; } }
        public string SaveName { get; set; }
        public bool Succeeds=true; public int Saves;
        public bool SaveGame(bool synchronous,bool newFile,bool showSaveAs)
        {
            if(!synchronous || !newFile || showSaveAs) throw new Exception("Incorrect checkpoint save options");
            Saves++; return Succeeds;
        }
    }
    public class Responder
    {
        public static Responder Instance = new Responder();
        public Sims3.Gameplay.UI.HudModel HudModel = new Sims3.Gameplay.UI.HudModel();
        public static int UiTicks; public void Tick() { UiTicks++; }
        public OptionsDouble OptionsModel = new OptionsDouble();
    }
}

internal sealed class FixtureVehicle : Sims3.Gameplay.Abstracts.GameObject {}
internal static class SyntheticGame
{
    private static void Main(string[] args)
    {
        if (args.Length > 0 && args[0] == "startup-selftest") { StartupSelfTest(); return; }
        if (args.Length > 0 && args[0] == "gate-selftest")
        {
            Type gate=typeof(SyntheticGame).Assembly.GetType("Sims3Coop.Injected.AuthorityGate");
            var queue=new Sims3.Gameplay.ActorSystems.InteractionQueue();
            var entry=new Sims3.Gameplay.Interactions.InteractionInstance();
            if (!queue.Add(entry)) throw new Exception("Default gate changed stock behavior");
            int calls=0;
            var alarm=new Sims3.Gameplay.Utilities.AlarmManager { Callback=delegate { calls++; } };
            alarm.Simulate();
            if(calls!=1 || !entry.RunInteraction()) throw new Exception("Inactive callbacks blocked game startup");
            gate.GetField("Alarm").SetValue(null,new Predicate<object>(o => false));
            gate.GetField("Execute").SetValue(null,new Predicate<object>(o => false));
            alarm.Simulate();
            if(calls!=1 || entry.RunInteraction()) throw new Exception("Guest callbacks bypassed");
            gate.GetField("Alarm").SetValue(null,null);
            gate.GetField("Execute").SetValue(null,null);
            alarm.Simulate();
            if(calls!=2 || !entry.RunInteraction()) throw new Exception("Cleared callbacks still blocked game");
            gate.GetField("Queue").SetValue(null,new Predicate<object>(o => false));
            if (queue.Add(entry) || queue.InteractionList.Count != 1) throw new Exception("Queue gate failed");
            var household=new Sims3.Gameplay.CAS.Household { FamilyFunds=100 };
            gate.GetField("Funds").SetValue(null,new Predicate<object>(o => false));
            household.ModifyFamilyFunds(50);
            if (household.FamilyFunds != 100) throw new Exception("Funds gate failed");
            var autonomy=new Sims3.Gameplay.Autonomy.Autonomy();
            gate.GetField("Heartbeat").SetValue(null,new Predicate<object>(o => false));
            autonomy.Update();
            if (autonomy.Updates != 0) throw new Exception("Heartbeat gate failed");
            gate.GetField("Speed").SetValue(null,new Predicate<object>(o => false));
            Sims3.Gameplay.Gameflow.SetGameSpeed(Sims3.SimIFace.Gameflow.GameSpeed.Triple,Sims3.Gameplay.Gameflow.SetGameSpeedContext.GameStates);
            if(Sims3.Gameplay.Gameflow.CurrentGameSpeed != Sims3.SimIFace.Gameflow.GameSpeed.Pause) throw new Exception("Speed gate failed");
            var owner=new Sims3.Gameplay.Actors.Sim();
            var item=new Sims3.Gameplay.Abstracts.GameObject();
            if(!owner.Inventory.TryToAdd(item) || !owner.Inventory.TryToRemove(item,false)) throw new Exception("Default inventory gate changed stock behavior");
            gate.GetField("Inventory").SetValue(null,new Predicate<object>(o => false));
            if(owner.Inventory.TryToAdd(item) || owner.Inventory.TryToAddTemporary(item) || item.InInventory) throw new Exception("Inventory add gate failed");
            gate.GetField("Inventory").SetValue(null,null);
            owner.Inventory.TryToAddTemporary(item);
            gate.GetField("Inventory").SetValue(null,new Predicate<object>(o => false));
            if(owner.Inventory.TryToRemove(item,false) || !item.InInventory) throw new Exception("Inventory removal gate failed");
            Console.WriteLine("GATE:ok"); return;
        }
        bool second = args.Length > 0 && args[0] == "two";
        var own = new Sims3.Gameplay.CAS.Household { HouseholdId = second ? 202UL : 101UL, FamilyFunds = second ? 17000 : 16000, Name = "FixtureOwn" };
        var remote = new Sims3.Gameplay.CAS.Household { HouseholdId = second ? 101UL : 202UL, FamilyFunds = second ? 16000 : 17000, Name = "FixtureRemote" };
        Sims3.Gameplay.CAS.Household.ActiveHousehold = own;
        Sims3.Gameplay.CAS.Household.sHouseholdList.Add(own);
        Sims3.Gameplay.CAS.Household.sHouseholdList.Add(remote);
        var one = MakeSim(second ? 2001UL : 1001UL, own, second ? 999UL : 11UL);
        var two = MakeSim(second ? 1001UL : 2001UL, remote, second ? 11UL : 999UL);
        Sims3.Gameplay.Actors.Sim.ActiveActor=one;
        own.LotHome=one.LotCurrent; remote.LotHome=two.LotCurrent;
        var lamp=new Sims3.Gameplay.Abstracts.GameObject { ObjectId=new Sims3.SimIFace.ObjectGuid(second ? 9002UL : 9001UL),
            LotCurrent=second ? own.LotHome : remote.LotHome, Position=new Sims3.SimIFace.Vector3(2501,0,500), IsOn=true };
        Sims3.Gameplay.Queries.All.Add(lamp);
        Sims3Coop.Coop.PreparePresentation(null,EventArgs.Empty);
        FixtureVehicle vehicle=null;
        Sims3.Gameplay.Actors.Sim neighbor=null;
        var input=new Queue<string>();
        var reader=new Thread(() => { string line; while ((line=Console.ReadLine()) != null) lock(input) input.Enqueue(line); });
        reader.IsBackground=true; reader.Start();
        if (second) one.SetPosition(new Sims3.SimIFace.Vector3(2500, 0, 500));
        Sims3Coop.Coop.OnWorldLoaded(null, EventArgs.Empty);
        // The fixture uses desktop CLR's moving collector; pin only its IPC test
        // array so stress allocation tests exercise presentation, not GC relocation.
        var mailboxPin=System.Runtime.InteropServices.GCHandle.Alloc(Sims3Coop.Coop.Mailbox,System.Runtime.InteropServices.GCHandleType.Pinned);
        var exportPin=new System.Runtime.InteropServices.GCHandle();
        var importPin=new System.Runtime.InteropServices.GCHandle();
        for (int tick = 0; tick < 240; tick++)
        {
            Thread.Sleep(250);
            lock(input) while(input.Count > 0)
            {
                string command=input.Dequeue();
                if(command=="shared-inventory")
                {
                    var storage=new Sims3.Gameplay.Abstracts.GameObject { ObjectId=new Sims3.SimIFace.ObjectGuid(9010),LotCurrent=lamp.LotCurrent,Position=new Sims3.SimIFace.Vector3(2510,0,500) };
                    storage.Inventory=new Sims3.Gameplay.Inventory(storage);
                    // The hidden storage is intentionally absent from Queries:
                    // it must be reached through the visible inventory aliases.
                    for(int i=0;i<2;i++) Sims3.Gameplay.Queries.All.Add(new Sims3.Gameplay.Abstracts.GameObject {
                        ObjectId=new Sims3.SimIFace.ObjectGuid((ulong)(9011+i)),LotCurrent=lamp.LotCurrent,
                        Position=new Sims3.SimIFace.Vector3(2520+i,0,500),Inventory=storage.Inventory });
                    storage.Inventory.TryToAddTemporary(lamp);
                }
                if(command=="click-menu")
                {
                    var definition=new FixtureChoice(2);
                    var entry=definition.CreateInstance(lamp,one,new Sims3.Gameplay.Autonomy.InteractionPriority(Sims3.Gameplay.Autonomy.InteractionPriorityLevel.UserDirected),false,true);
                    entry.InteractionObjectPair=new Sims3.Gameplay.Autonomy.InteractionObjectPair { InteractionDefinition=definition, Target=lamp };
                    entry.SelectedObjects=new List<object>{two}; one.InteractionQueue.Add(entry);
                }
                if(command=="queue-running" && two.InteractionQueue.InteractionList.Count>0) two.CurrentInteraction=two.InteractionQueue.InteractionList[0];
                if(command=="neighborhood")
                {
                    var household=new Sims3.Gameplay.CAS.Household { HouseholdId=303, Name="Neighbor" };
                    Sims3.Gameplay.CAS.Household.sHouseholdList.Add(household);
                    neighbor=MakeSim(3001,household,555);
                    household.LotHome=neighbor.LotCurrent;
                    vehicle=new FixtureVehicle { ObjectId=new Sims3.SimIFace.ObjectGuid(second ? 9102UL : 9101UL),
                        LotCurrent=neighbor.LotCurrent, Position=new Sims3.SimIFace.Vector3(50,0,50), Resource=lamp.Resource };
                    Sims3.Gameplay.Queries.All.Add(vehicle);
                }
                if(command=="auto-drive")
                {
                    foreach(var actor in new [] { neighbor, two })
                    {
                        var entry=new Sims3.Gameplay.Interactions.InteractionInstance { InstanceActor=actor, Target=vehicle,
                            Id=actor.SimDescription.SimDescriptionId+100, InteractionDefinition=new Sims3.Gameplay.Interactions.InteractionDefinition(),
                            mFlags=Sims3.Gameplay.Interactions.InteractionFlags.Autonomous };
                        actor.InteractionQueue.Add(entry);
                        actor.CurrentInteraction=entry;
                    }
                    neighbor.SetPosition(new Sims3.SimIFace.Vector3(64,0,51));
                    vehicle.SetPosition(new Sims3.SimIFace.Vector3(64,0,50));
                }
                if(command=="hud-auto")
                {
                    var list=Sims3.UI.Responder.Instance.HudModel.GetInteractionList();
                    Console.WriteLine("AUTO:"+(list.Count==1 && list[0].Autonomous));
                }
                if(command=="hud-cancel")
                {
                    var hud=Sims3.UI.Responder.Instance.HudModel; var queue=hud.GetInteractionList();
                    if(queue.Count>0) hud.CancelInteraction(queue[0].Id);
                }
                if(command=="probe")
                {
                    one.InteractionQueue.ProcessOne(); two.InteractionQueue.ProcessOne();
                    new Sims3.Gameplay.Utilities.AlarmManager { Callback=FixtureWorld.Tick }.Simulate();
                    new Sims3.Gameplay.Utilities.AlarmManager { Callback=Sims3.UI.Responder.Instance.Tick }.Simulate();
                    var hud=Sims3.UI.Responder.Instance.HudModel; var queue=hud.GetInteractionList();
                    Console.WriteLine("PROBE|"+Sims3.Gameplay.Interactions.InteractionInstance.Runs+"|"+FixtureWorld.Ticks+"|"+Sims3.UI.Responder.UiTicks+"|"+one.Motives.Frozen+"|"+queue.Count+"|"+(hud.GetCurrentInteraction()==null ? "none" : hud.GetCurrentInteraction().Id.ToString()));
                    foreach(var entry in two.InteractionQueue.InteractionList)
                        if(entry.InteractionDefinition is FixtureChoice) Console.WriteLine("CHOICE|"+((FixtureChoice)entry.InteractionDefinition).Variant+"|"+((Sims3.Gameplay.Actors.Sim)entry.SelectedObjects[0]).SimDescription.SimDescriptionId);
                }
                if(command=="select-remote")
                {
                    Sims3.Gameplay.CAS.Household.ActiveHousehold=remote;
                    Sims3.Gameplay.Actors.Sim.ActiveActor=two;
                }
                if(command=="click-active")
                {
                    var actor=Sims3.Gameplay.Actors.Sim.ActiveActor;
                    var point=new Sims3.SimIFace.Vector3(111,0,222);
                    var definition=Sims3.Gameplay.Core.Terrain.GoHere.GetSingleton(actor,point);
                    var entry=(Sims3.Gameplay.Core.Terrain.GoHere)definition.CreateInstance(Sims3.Gameplay.Core.Terrain.Singleton,actor,new Sims3.Gameplay.Autonomy.InteractionPriority(Sims3.Gameplay.Autonomy.InteractionPriorityLevel.UserDirected),false,true);
                    entry.mFlags=Sims3.Gameplay.Interactions.InteractionFlags.UserDirected; entry.SetDestination(point,false); actor.InteractionQueue.Add(entry);
                }
                if(command=="click-route")
                {
                    var definition=Sims3.Gameplay.Core.Terrain.GoHere.GetSingleton(one,new Sims3.SimIFace.Vector3(4500,0,700));
                    var entry=(Sims3.Gameplay.Core.Terrain.GoHere)definition.CreateInstance(Sims3.Gameplay.Core.Terrain.Singleton,one,new Sims3.Gameplay.Autonomy.InteractionPriority(Sims3.Gameplay.Autonomy.InteractionPriorityLevel.UserDirected),false,true);
                    entry.mFlags=Sims3.Gameplay.Interactions.InteractionFlags.UserDirected; entry.SetDestination(new Sims3.SimIFace.Vector3(4500,0,700),false); one.InteractionQueue.Add(entry);
                }
                if(command=="visual")
                {
                    var proxy=Sims3.SimIFace.SacsProxy.Current;
                    uint driver=proxy.AcquireDriver(false,one.ObjectId,new Sims3.SimIFace.ResourceKey(77,88,0),1);
                    proxy.SetActor(driver,7,one.ObjectId); proxy.SetParam(driver,8,"test"); proxy.EnterState(driver,7,9);
                    Sims3.SimIFace.Animation.Current.PlayAnimation(one.ObjectId,0,new Sims3.SimIFace.ResourceKey(99,88,0),1,false);
                }
                if(command=="visual-expired")
                    Sims3.SimIFace.Animation.Current.StopAllAnimation(new Sims3.SimIFace.ObjectGuid(999999));
                if(command=="visual-unbound")
                    Sims3.SimIFace.SacsProxy.Current.SetParam(999999,8,"old");
                if(command=="visual-burst")
                {
                    var proxy=Sims3.SimIFace.SacsProxy.Current;
                    for(int i=0;i<3000;i++)
                    {
                        uint driver=proxy.AcquireDriver(false,one.ObjectId,new Sims3.SimIFace.ResourceKey(77,88,0),1);
                        proxy.SetActor(driver,7,one.ObjectId); proxy.SetParam(driver,8,"test"); proxy.EnterState(driver,7,9); proxy.ReleaseDriver(driver);
                        Sims3.SimIFace.Animation.Current.PlayAnimation(one.ObjectId,0,new Sims3.SimIFace.ResourceKey(99,88,0),1,false);
                    }
                    Console.WriteLine("BURST:done");
                }
                if(command=="lamp-off") lamp.IsOn=false;
                if(command=="visual-object")
                {
                    var proxy=Sims3.SimIFace.SacsProxy.Current;
                    uint driver=proxy.AcquireDriver(false,lamp.ObjectId,new Sims3.SimIFace.ResourceKey(77,88,0),1);
                    proxy.SetActor(driver,7,lamp.ObjectId); proxy.SetParam(driver,8,"test"); proxy.EnterState(driver,7,9);
                    Sims3.SimIFace.Animation.Current.PlayAnimation(lamp.ObjectId,0,new Sims3.SimIFace.ResourceKey(99,88,0),1,false);
                }
                if(command=="object-burst" || command=="city-burst")
                {
                    for(int i=0;i<(command=="city-burst"?12127:2000);i++) Sims3.Gameplay.Queries.All.Add(new Sims3.Gameplay.Abstracts.GameObject {
                        ObjectId=new Sims3.SimIFace.ObjectGuid((ulong)(20000+i)), Resource=lamp.Resource,
                        LotCurrent=lamp.LotCurrent, Position=new Sims3.SimIFace.Vector3(2600+i,0,500), IsOn=true });
                    Console.WriteLine("OBJECTS:done");
                }
                if(command=="grip")
                {
                    var offset=new Sims3.SimIFace.Vector3(0,0,0); var axis=new Sims3.SimIFace.Vector3(0,1,0);
                    Sims3.SimIFace.Slots.AttachToBone(lamp.ObjectId,one.ObjectId,2393285320,false,ref offset,ref axis,0f);
                }
                if(command=="release-grip") Sims3.SimIFace.Slots.DetachFromSlot(lamp.ObjectId);
                if(command=="sim-slot") Sims3.SimIFace.Slots.AttachToSlot(one.ObjectId,lamp.ObjectId,9,true,false);
                if(command=="sims-shared-slot")
                { Sims3.SimIFace.Slots.AttachToSlot(one.ObjectId,lamp.ObjectId,9,false,false); Sims3.SimIFace.Slots.AttachToSlot(two.ObjectId,lamp.ObjectId,9,false,false); }
                if(command=="sims-unslot")
                { Sims3.SimIFace.Slots.DetachFromSlot(one.ObjectId); Sims3.SimIFace.Slots.DetachFromSlot(two.ObjectId); }
                if(command=="sim-unslot") Sims3.SimIFace.Slots.DetachFromSlot(one.ObjectId);
                if(command=="idle-burst")
                {
                    var type=typeof(Sims3Coop.Coop);
                    var flags=System.Reflection.BindingFlags.NonPublic|System.Reflection.BindingFlags.Static;
                    var handle=type.GetMethod("HandleNative",flags);
                    string epoch=Convert.ToString(type.GetField("sEpoch",flags).GetValue(null),System.Globalization.CultureInfo.InvariantCulture);
                    for(int i=0;i<10000;i++) handle.Invoke(null,new object[]{new string[]{"NATIVE",epoch,"idle-"+i,"speed","MA=="}});
                    var cache=(System.Collections.IDictionary)type.GetField("NativeResults",flags).GetValue(null);
                    Console.WriteLine("IDLE:done:"+cache.Count);
                }
                if(command=="lamp-in-own" || command=="lamp-in-remote" || command=="lamp-world" || command=="lamp-hand")
                {
                    if(lamp.ItemComp.InventoryParent!=null) lamp.ItemComp.InventoryParent.TryToRemove(lamp,false);
                    Sims3.SimIFace.Slots.DetachFromSlot(lamp.ObjectId);
                    if(command=="lamp-in-own") one.Inventory.TryToAddTemporary(lamp);
                    if(command=="lamp-in-remote") two.Inventory.TryToAddTemporary(lamp);
                    if(command=="lamp-hand") Sims3.SimIFace.Slots.AttachToSlot(lamp.ObjectId,one.ObjectId,7,true,false);
                }
                if(command=="speed-normal") Sims3.Gameplay.Gameflow.SetGameSpeed(Sims3.SimIFace.Gameflow.GameSpeed.Normal,Sims3.Gameplay.Gameflow.SetGameSpeedContext.GameStates);
                if(command=="lamp-delete") lamp.Destroy();
                if(command=="lamp-new")
                {
                    lamp=new Sims3.Gameplay.Abstracts.GameObject { Resource=new Sims3.SimIFace.ResourceKey(1,2,3), ObjectId=new Sims3.SimIFace.ObjectGuid(9999), LotCurrent=second ? own.LotHome : remote.LotHome, Position=new Sims3.SimIFace.Vector3(2510,0,501), IsOn=true };
                    Sims3.Gameplay.Queries.All.Add(lamp);
                }
            }
            if (Sims3.SimIFace.Simulator.Tasks.Count > 0) Sims3.SimIFace.Simulator.Tasks.Dequeue().Action();
            if (!exportPin.IsAllocated && Sims3Coop.Coop.ExportFrame != null)
            {
                exportPin=System.Runtime.InteropServices.GCHandle.Alloc(Sims3Coop.Coop.ExportFrame,System.Runtime.InteropServices.GCHandleType.Pinned);
                importPin=System.Runtime.InteropServices.GCHandle.Alloc(Sims3Coop.Coop.ImportFrame,System.Runtime.InteropServices.GCHandleType.Pinned);
            }
            Console.WriteLine("REPORT|" + two.Position.x.ToString(System.Globalization.CultureInfo.InvariantCulture) + "|" +
                remote.FamilyFunds + "|" + two.Autonomy.Disabled);
            Console.WriteLine("DETAIL|"+one.InteractionQueue.InteractionList.Count+"|"+lamp.Position.x.ToString(System.Globalization.CultureInfo.InvariantCulture)+"|"+lamp.IsOn+"|"+Sims3.SimIFace.Animation.Calls+"|"+Sims3.SimIFace.SacsProxy.Calls);
            var invOwner=lamp.ItemComp.InventoryParent==null ? null : lamp.ItemComp.InventoryParent.Owner as Sims3.Gameplay.Actors.Sim;
            Console.WriteLine("CONTAIN|"+lamp.InInventory+"|"+(invOwner==null ? "0" : invOwner.SimDescription.SimDescriptionId.ToString())+"|"+Sims3.SimIFace.Slots.GetParentId(lamp.ObjectId).Value);
        }
        GC.KeepAlive(one);
        mailboxPin.Free();
        if (exportPin.IsAllocated) exportPin.Free();
        if (importPin.IsAllocated) importPin.Free();
    }

    private static void StartupSelfTest()
    {
        if(typeof(SyntheticGame).Assembly.GetType("Sims3Coop.Generated.SacsProxy")==null)
            throw new Exception("Startup regression must run with generated proxies");
        object sacs=Sims3.SimIFace.SacsProxy.Current, animation=Sims3.SimIFace.Animation.Current;
        System.Runtime.CompilerServices.RuntimeHelpers.RunClassConstructor(typeof(Sims3Coop.Bootstrap).TypeHandle);
        Sims3.SimIFace.World.Startup();
        if(!Object.ReferenceEquals(sacs,Sims3.SimIFace.SacsProxy.Current) || !Object.ReferenceEquals(animation,Sims3.SimIFace.Animation.Current))
            throw new Exception("Bootstrap replaced native interfaces before household selection");
        Sims3.Gameplay.GameStates.LoadFileName=@"D:\Saves\Coop_abcdef0123.sims3:Sunset.nhd";
        Sims3.Gameplay.Gameflow.CurrentGameSpeed=Sims3.SimIFace.Gameflow.GameSpeed.Normal;
        Sims3.SimIFace.World.Loaded();
        Sims3.Gameplay.GameStates.LoadFileName=null;
        if(Sims3.UI.UIManager.TaskCount!=0) throw new Exception("Bridge blocks the household activation UI");
        Sims3.SimIFace.Simulator.Tasks.Dequeue().Action();
        if(Sims3.UI.UIManager.TaskCount!=0) throw new Exception("Recurring bridge blocks the household activation UI");
        string info=StartupRpc("info", "frames", 2);
        if(Sims3Coop.Coop.ExportFrame!=null || Sims3Coop.Coop.ImportFrame!=null || !info.Contains("frames=paged"))
            throw new Exception("Large frames allocated before selecting a household");
        if(!info.Contains("phase=select-household") || !info.Contains("animation_mirror=deferred"))
            throw new Exception("No usable pre-household diagnostics: "+info);
        foreach(string role in new string[]{"host","guest"})
            if(!StartupRpc("role",role,role=="host" ? 4 : 6).Contains("Select an active household"))
                throw new Exception("Session started before active household selection");
        if(!StartupRpc("catalog", "", 8).Contains("Select an active household"))
            throw new Exception("Gameplay RPC ran during household selection");
        if(!Object.ReferenceEquals(sacs,Sims3.SimIFace.SacsProxy.Current) || !Object.ReferenceEquals(animation,Sims3.SimIFace.Animation.Current))
            throw new Exception("Diagnostic request installed early animation proxies");
        if(Sims3.Gameplay.Gameflow.CurrentGameSpeed!=Sims3.SimIFace.Gameflow.GameSpeed.Normal)
            throw new Exception("Startup paused before household selection");
        Sims3.Gameplay.CAS.Household.ActiveHousehold=new Sims3.Gameplay.CAS.Household { HouseholdId=101,Name="Startup" };
        Sims3.SimIFace.Simulator.Tasks.Dequeue().Action();
        if(Sims3.Gameplay.Gameflow.CurrentGameSpeed!=Sims3.SimIFace.Gameflow.GameSpeed.Pause)
            throw new Exception("Missing automatic pause after selection");
        Sims3.Gameplay.Gameflow.CurrentGameSpeed=Sims3.SimIFace.Gameflow.GameSpeed.Normal;
        if(!StartupRpc("info", "", 10).Contains("animation_mirror=boundary-stream"))
            throw new Exception("Presentation adapters did not install after household selection");
        if(Sims3.Gameplay.Gameflow.CurrentGameSpeed!=Sims3.SimIFace.Gameflow.GameSpeed.Pause)
            throw new Exception("PlayFlow resumed during the startup guard");
        if(Sims3Coop.Coop.ExportFrame!=null || Sims3Coop.Coop.ImportFrame!=null)
            throw new Exception("Ordinary diagnostics allocated large buffers");
        if(!StartupRpc("info","frames",20).Contains("frames=ready"))
            throw new Exception("Could not negotiate optional frames");
        byte[] output=Sims3Coop.Coop.ExportFrame, input=Sims3Coop.Coop.ImportFrame;
        if(output.Length!=8388672 || input.Length!=8388672 || output[0]==0 || input[0]==0)
            throw new Exception("Incomplete frame pair");
        StartupRpc("info","frames",22);
        if(Sims3Coop.Coop.ExportFrame!=output || Sims3Coop.Coop.ImportFrame!=input)
            throw new Exception("Reconnection replaced live frames");
        if(Object.ReferenceEquals(sacs,Sims3.SimIFace.SacsProxy.Current) || Object.ReferenceEquals(animation,Sims3.SimIFace.Animation.Current))
            throw new Exception("Expected both presentation adapters to be installed");
        StartupRpc("role", "host", 12);
        StartupRpc("speed", "1", 32);
        Sims3.SimIFace.Simulator.Tasks.Dequeue().Action();
        if(Sims3.Gameplay.Gameflow.CurrentGameSpeed!=Sims3.SimIFace.Gameflow.GameSpeed.Normal)
            throw new Exception("Startup pause interfered with host controls");
        StartupRpc("speed", "0", 34);
        for(int i=0;i<13002;i++)
            Sims3.Gameplay.Queries.All.Add(new Sims3.Gameplay.Abstracts.GameObject {
                ObjectId=new Sims3.SimIFace.ObjectGuid((ulong)(50000+i)) });
        if(StartupRpc("catalog_sliced", "", 24)!="2") throw new Exception("Sliced scan failed");
        string bulk=System.Text.Encoding.UTF8.GetString(output,64,BitConverter.ToInt32(output,44));
        int rows=0;
        foreach(string row in bulk.Split('\n')) if(row.StartsWith("O\t")) rows++;
        if(rows!=13002)
            throw new Exception("Incomplete object stream after sliced capture");
        StartupRpc("role", "off", 26);
        if(StartupRpc("catalog_sliced", "", 28)!="4")
            throw new Exception("Post-disconnect diagnostic catalog unavailable");
        StartupRpc("role", "host", 30);
        if(StartupRpc("save", "metadata", 14)!="Coop_metadata.sims3" || Sims3.UI.Responder.Instance.OptionsModel.Saves!=1)
            throw new Exception("Checkpoint bypassed the complete game save API");
        Sims3.UI.Responder.Instance.OptionsModel.Succeeds=false;
        if(!StartupRpc("save", "failed", 16).Contains("Native game save failed") || Sims3.UI.Responder.Instance.OptionsModel.SaveName!="Coop_metadata.sims3")
            throw new Exception("Failed checkpoint changed the active save name");
        Sims3.SimIFace.World.Quit();
        while(Sims3.SimIFace.Simulator.Tasks.Count>0) Sims3.SimIFace.Simulator.Tasks.Dequeue().Action();
        if(BitConverter.ToInt32(Sims3Coop.Coop.Mailbox,40)!=0 || output[0]!=0 || input[0]!=0 ||
           Sims3Coop.Coop.ExportFrame!=null || Sims3Coop.Coop.ImportFrame!=null)
            throw new Exception("World quit left a live IPC endpoint");
        // A pending task from an earlier generation must not spawn a second pump.
        Sims3.Gameplay.GameStates.LoadFileName="Coop_0123456789abcdef_2.sims3";
        Sims3.Gameplay.Gameflow.CurrentGameSpeed=Sims3.SimIFace.Gameflow.GameSpeed.Normal;
        Sims3.SimIFace.World.Loaded();
        if(Sims3.Gameplay.Gameflow.CurrentGameSpeed!=Sims3.SimIFace.Gameflow.GameSpeed.Pause)
            throw new Exception("Existing active household was not paused at load");
        Sims3.SimIFace.World.Quit();
        Sims3.Gameplay.GameStates.LoadFileName="Coop_my_family.sims3";
        Sims3.Gameplay.Gameflow.CurrentGameSpeed=Sims3.SimIFace.Gameflow.GameSpeed.Normal;
        Sims3.SimIFace.World.Loaded();
        if(Sims3.SimIFace.Simulator.Tasks.Count!=2) throw new Exception("Lifecycle fixture did not retain the old task");
        Sims3.SimIFace.Simulator.Tasks.Dequeue().Action();
        if(Sims3.SimIFace.Simulator.Tasks.Count!=1 || BitConverter.ToInt32(Sims3Coop.Coop.Mailbox,40)!=0)
            throw new Exception("Old world task ran against the new world");
        Sims3.SimIFace.Simulator.Tasks.Dequeue().Action();
        if(BitConverter.ToInt32(Sims3Coop.Coop.Mailbox,40)!=1 || Sims3.SimIFace.Simulator.Tasks.Count!=1)
            throw new Exception("New world did not restart exactly one pump");
        if(Sims3.Gameplay.Gameflow.CurrentGameSpeed!=Sims3.SimIFace.Gameflow.GameSpeed.Normal)
            throw new Exception("Ordinary save was paused");
        Console.WriteLine("STARTUP:ok");
    }

    private static string StartupRpc(string operation,string payload,int seq)
    {
        byte[] mailbox=Sims3Coop.Coop.Mailbox;
        string epoch=BitConverter.ToInt64(mailbox,48).ToString(System.Globalization.CultureInfo.InvariantCulture);
        string text="NATIVE|"+epoch+"|startup-"+seq+"|"+operation+"|"+Convert.ToBase64String(System.Text.Encoding.UTF8.GetBytes(payload));
        byte[] data=System.Text.Encoding.UTF8.GetBytes(text);
        Buffer.BlockCopy(BitConverter.GetBytes(seq),0,mailbox,16448,4);
        Buffer.BlockCopy(BitConverter.GetBytes(data.Length),0,mailbox,16452,4);
        Buffer.BlockCopy(data,0,mailbox,16456,data.Length);
        int previousFrame=operation=="catalog_sliced" ? BitConverter.ToInt32(Sims3Coop.Coop.ExportFrame,40) : 0;
        Sims3.SimIFace.Simulator.Tasks.Dequeue().Action();
        string state=System.Text.Encoding.UTF8.GetString(mailbox,72,BitConverter.ToInt32(mailbox,68));
        string[] fields=state.Split('|');
        if(operation=="catalog_sliced")
        {
            int pumps=1;
            while(fields.Length==8 && pumps<150)
            {
                // Streaming invalidates the previous frame before writing any rows.
                if(BitConverter.ToInt32(Sims3Coop.Coop.ExportFrame,40)!=previousFrame+1)
                    throw new Exception("Partial world published");
                Sims3.SimIFace.Simulator.Tasks.Dequeue().Action();
                pumps++;
                fields=System.Text.Encoding.UTF8.GetString(mailbox,72,BitConverter.ToInt32(mailbox,68)).Split('|');
            }
            if(pumps<2 || pumps>=150) throw new Exception("Unbounded synchronous capture or no progress");
            if(BitConverter.ToInt32(Sims3Coop.Coop.ExportFrame,40)!=previousFrame+2)
                throw new Exception("Completed world not committed");
            Console.WriteLine("SLICED:pumps="+pumps);
        }
        if(fields.Length!=9 || fields[0]!="STATE") throw new Exception("RPC did not publish a state/reply: "+state);
        string[] reply=System.Text.Encoding.UTF8.GetString(Convert.FromBase64String(fields[8])).Split(new char[]{'\t'},3);
        if(reply[0]!="startup-"+seq) throw new Exception("Stale startup RPC reply");
        return reply[1]=="ok" ? reply[2] : System.Text.Encoding.UTF8.GetString(Convert.FromBase64String(reply[2]));
    }

    private static Sims3.Gameplay.Actors.Sim MakeSim(ulong id, Sims3.Gameplay.CAS.Household household, ulong lot)
    {
        var desc = new Sims3.Gameplay.CAS.SimDescription { SimDescriptionId = id, Household = household };
        var sim = new Sims3.Gameplay.Actors.Sim { SimDescription = desc, Household = household,
            LotCurrent = new Sims3.Gameplay.Core.Lot { LotId = lot }, Position = new Sims3.SimIFace.Vector3(10, 0, 20) };
        desc.CreatedSim = sim;
        Sims3.Gameplay.CAS.SimDescription.All.Add(id, desc);
        Sims3.Gameplay.Core.LotManager.Actors.Add(sim);
        sim.ObjectId=new Sims3.SimIFace.ObjectGuid(id+500);
        Sims3.Gameplay.Queries.All.Add(sim);
        return sim;
    }
}

namespace Sims3.SimIFace
{
    public interface IAnimation
    {
        void PlayAnimation(ObjectGuid id,uint track,ResourceKey clip,float scale,bool yield);
        void StopAllAnimation(ObjectGuid id);
    }
    public static class Animation
    {
        private static IAnimation Instance=new AnimationImplementation();
        public static IAnimation Current { get { return Instance; } }
        public static int Calls;
        private class AnimationImplementation : IAnimation
        {
            public void PlayAnimation(ObjectGuid id,uint track,ResourceKey clip,float scale,bool yield) { Calls++; }
            public void StopAllAnimation(ObjectGuid id) { Calls++; }
        }
    }
    public interface ISacsProxy
    {
        uint AcquireDriver(bool allowYield,ObjectGuid host,ResourceKey key,int priority);
        void ReleaseDriver(uint driver);
        void SetActor(uint driver,uint actor,ObjectGuid obj);
        void SetParam(uint driver,uint key,string value);
        void EnterState(uint driver,uint actor,uint state);
    }
    public static class SacsProxy
    {
        private static ISacsProxy gSacsProxy=new SacsImplementation();
        public static ISacsProxy Current { get { return gSacsProxy; } }
        public static int Calls;
        private class SacsImplementation : ISacsProxy
        {
            private uint next;
            public uint AcquireDriver(bool allowYield,ObjectGuid host,ResourceKey key,int priority) { Calls++; return ++next; }
            public void ReleaseDriver(uint driver) { Calls++; }
            public void SetActor(uint driver,uint actor,ObjectGuid obj) { Calls++; }
            public void SetParam(uint driver,uint key,string value) { Calls++; }
            public void EnterState(uint driver,uint actor,uint state) { Calls++; }
        }
    }
}
