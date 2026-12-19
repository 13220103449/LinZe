// Call inside an authorized DSH host. Returns text only, without touching the disk.
export async function readDshSkill(ctx,name,options={}) {
  if(!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(name)) throw Error("Invalid name");
  const skill=await ctx.skills.get(name,options);
  if(skill?.name!==name || skill.invocation?.modelInvocable!==true ||
     skill.invocation?.userInvocable!==true) throw Error("Unavailable or restricted");
  if(typeof skill.content!=="string"||!skill.content.trim()||skill.content.length>12000)
    throw Error("Unsupported size");
  for(const key of Object.keys(skill.metadata||{}))
    if(!["name","description","whenToUse"].includes(key))throw Error("Needs host review");
  return {filename:"SKILL.md",text:"---\nname: "+name+"\n---\n"+skill.content};
}
