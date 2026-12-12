using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text;
using Sims3.Gameplay.Abstracts;
using Sims3.Gameplay.Actors;
using Sims3.Gameplay.Autonomy;
using Sims3.Gameplay.CAS;
using Sims3.Gameplay.Interfaces;
using Sims3.Gameplay.Interactions;
namespace Sims3Coop
{
    public static partial class Coop
    {
        // Only compare engine-owned definitions. Never construct a remote type or
        // write its fields from the wire. Unknown field shapes reject the choice.
        private static string Variant(InteractionDefinition definition)
        {
            SortedDictionary<string, string> fields = new SortedDictionary<string, string>();
            for (Type type = definition.GetType(); type != null && type != typeof(object); type = type.BaseType)
                foreach (FieldInfo field in type.GetFields(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly))
                {
                    object value = field.GetValue(definition);
                    string token;
                    if (value == null) token = "null";
                    else if (value is string || value is bool || value.GetType().IsPrimitive || value.GetType().IsEnum) token = value.GetType().FullName + ":" + Convert.ToString(value, Inv);
                    else if (value is SimDescription) token = "desc:" + ((SimDescription)value).SimDescriptionId.ToString(Inv);
                    else if (value is GameObject) { GameObjectTarget id = TargetIdentity(value); if (id == null) throw new InvalidOperationException("Unbound menu field"); token = "object:" + id.Id; }
                    else throw new InvalidOperationException("Menu field needs a codec: " + field.FieldType.FullName);
                    fields.Add(type.FullName + "." + field.Name, B64(token));
                    if (fields.Count > 48) throw new InvalidOperationException("Menu variant too large");
                }
            StringBuilder output = new StringBuilder();
            foreach (KeyValuePair<string, string> field in fields) output.Append(B64(field.Key)).Append(':').Append(field.Value).Append(';');
            if (output.Length > 2048) throw new InvalidOperationException("Menu variant too large");
            return output.ToString();
        }
        private static string Choice(InteractionDefinition definition, Sim actor, IGameObject target, InteractionObjectPair pair)
        {
            string name = definition.GetInteractionName(actor, target, pair) ?? "";
            string[] path = definition.GetPath(actor.IsFemale) ?? new string[0];
            if (name.Length > 512 || path.Length > 12) throw new InvalidOperationException("Menu path too large");
            string variant;
            try { variant = Variant(definition); }
            catch (InvalidOperationException) { variant = "opaque-fields"; }
            // Opaque engine-owned data can still be selected by a UNIQUE caption
            // and path. Multiple matching definitions remain an explicit error.
            return B64(name) + "\t" + B64(string.Join("\n", path)) + "\t" + B64(variant);
        }
        private static string CaptureSelected(InteractionInstance entry)
        {
            StringBuilder output = new StringBuilder();
            List<object> selected = entry.SelectedObjects;
            if (selected != null) foreach (object value in selected)
            {
                SimDescription description = value as SimDescription;
                GameObjectTarget obj = TargetIdentity(value);
                if (description != null) output.Append("d:").Append(description.SimDescriptionId.ToString(Inv));
                else if (obj != null) output.Append("o:").Append(obj.Id);
                else throw new InvalidOperationException("Selected picker value needs a codec");
                output.Append('\n');
                if (output.Length > 1024) throw new InvalidOperationException("Too many picker selections");
            }
            return B64(output.ToString());
        }
        private static List<object> ResolveSelected(string encoded)
        {
            List<object> selected = new List<object>();
            foreach (string line in Encoding.UTF8.GetString(Convert.FromBase64String(encoded)).Split('\n'))
            {
                if (line.Length == 0) continue;
                if (selected.Count >= 32 || line.Length < 3) throw new InvalidOperationException("Invalid picker selection");
                if (line.StartsWith("o:")) selected.Add(NativeTarget(line.Substring(2)));
                else if (line.StartsWith("d:"))
                {
                    SimDescription desc = SimDescription.Find(ulong.Parse(line.Substring(2), Inv));
                    if (desc == null) throw new InvalidOperationException("Selected sim description is absent"); selected.Add(desc);
                }
                else throw new InvalidOperationException("Unknown picker selection kind");
            }
            return selected;
        }
    }
}
